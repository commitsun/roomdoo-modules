# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

import datetime
import logging

from odoo import _

from odoo.addons.component.core import Component

from ..booking_revision.booking_revision import _channex_cancels
from ..common.board import board_unit
from ..common.ota_payment import RETRYABLE_ERRORS

_logger = logging.getLogger(__name__)


class ChannelChannexPmsFolioImporter(Component):
    """Writes the folio.

    No ``_import_dependencies``: Odoo is the source of truth for the masters,
    so a room type Channex names and Odoo does not know is not something to
    fetch, it is a mapping that does not exist. That is checked before getting
    here, where it can be reported instead of crashing.
    """

    _name = "channel.channex.pms.folio.importer"
    _inherit = "channel.channex.importer"
    _apply_on = "channel.channex.pms.folio"

    #: The message being applied. ``_after_import`` is handed the binding and
    #: nothing else, and what has to become of the folio once it is written
    #: depends on what the message was.
    channex_message = {}

    def run(self, external_id, external_data=None, external_fields=None):
        self.channex_message = external_data or {}
        return super().run(
            external_id,
            external_data=external_data,
            external_fields=external_fields,
        )

    def _create(self, model, values):
        return super()._create(self._channex_context(model), values)

    def _update(self, binding, values):
        self._channex_drop_draft_invoices(binding)
        return super()._update(self._channex_context(binding), values)

    def _channex_drop_draft_invoices(self, binding):
        """An invoice still in draft for this folio stops saying what was sold
        the moment the booking changes at the OTA, so it goes and someone issues
        it again. Only draft ones: a posted invoice is reported on the revision
        and the message never gets here.
        """
        drafts = binding.odoo_id.move_ids.filtered(lambda move: move.state == "draft")
        if not drafts:
            return
        names = ", ".join(drafts.mapped("name"))
        drafts.button_cancel()
        drafts.unlink()
        binding.odoo_id.message_post(
            body=(
                _("Draft invoice %s deleted: the booking was cancelled at the OTA.")
                if _channex_cancels(self.channex_message)
                else _("Draft invoice %s deleted: the booking was modified at the OTA.")
            )
            % names
        )

    def _after_import(self, binding):
        cancels = _channex_cancels(self.channex_message)
        if cancels:
            result = self._channex_cancel_booking(binding)
        else:
            self._channex_price_board_services(binding)
            result = self._channex_reconfirm(binding)
        # In the transaction that confirms the folio, so whatever reads it next
        # -- a notification rule among them -- finds it paid.
        self._channex_import_ota_payments(
            binding, cancelled_now=cancels and binding.odoo_id.state == "cancel"
        )
        # The import runs with exports silenced, and not only Channex's: no
        # listener of any channel manager noticed the nights it took or freed.
        # Every reservation of the folio is published, whatever its state: the
        # cancelled ones are the nights given back. Channex already took the
        # booking off its availability, and sending it the number pms has is
        # what keeps the two from drifting apart. And a booking from an OTA
        # spends the quota of that very agency. The other channel managers of
        # the property have to stop selling the room it took.
        binding.odoo_id.reservation_ids._connector_publish_availability()
        return result

    def _channex_import_ota_payments(self, binding, cancelled_now):
        """Register on the folio what the OTA says it charged the guest.

        Opt-in per channel: nothing happens unless the channel of the booking
        is set up to register payments. Whatever fails in it must not lose the
        booking: its work is rolled back, logged and noted on the folio.
        Concurrency errors are raised, so that queue_job retries the message.
        """
        if not binding._channex_registers_ota_payments():
            return
        # Flush what the import left pending outside of the savepoint: inside,
        # its failures would be taken for failures of the payment and noted,
        # where they have always failed the message.
        self.env.flush_all()
        try:
            with self.env.cr.savepoint():
                binding._channex_sync_ota_payments(cancelled_now)
        except RETRYABLE_ERRORS:
            raise
        except Exception as error:
            _logger.exception(
                "Folio %s: the payment the OTA collected could not be registered",
                binding.odoo_id.id,
            )
            try:
                with self.env.cr.savepoint():
                    binding._channex_notify_ota_payment_error(error)
            except RETRYABLE_ERRORS:
                raise
            except Exception:
                _logger.exception(
                    "Folio %s: the OTA payment error could not be noted",
                    binding.odoo_id.id,
                )

    def _channex_price_board_services(self, binding):
        """Each night of a board service at what its rate plan published for
        it, which is what the room was priced net of.

        pms prices a board service by itself, on the day it is consumed: the
        morning after, for a breakfast. Should its price change from one day to
        the next, that is not what was taken off the room, and the stay would
        no longer come to what the OTA sold.

        Only for the stays the message keeps. A cancelled stay is not charged
        its board service at whatever price.
        """
        reservations = binding.odoo_id.reservation_ids.filtered(
            lambda r: r.state != "cancel"
        )
        for reservation in reservations:
            services = reservation.service_ids.filtered("is_board_service")
            for line in services.service_line_ids:
                night = line.date
                if line.product_id.consumed_on == "after":
                    night -= datetime.timedelta(days=1)
                line.price_unit = board_unit(
                    reservation.pricelist_id,
                    line.product_id,
                    reservation.pms_property_id,
                    night,
                )

    def _channex_cancel_booking(self, binding):
        """The booking is off at the OTA, so it is off here.

        Cancelled with nothing in the context, unlike the reservations a
        modification leaves behind: this is a guest calling off a stay, and what
        that costs is what the cancellation rule of the pricelist says it costs.
        pms works it out and charges it.

        A folio whose stay is already under way never gets here -- nobody is
        taken out of a room by a message, and that is reported on the message
        itself.
        """
        folio = binding.odoo_id
        folio.reservation_ids.filtered(lambda r: r.state != "cancel").action_cancel()
        # Cancelling the last live reservation cancels the folio with it. One
        # with no reservations at all has nobody to do it for it.
        if folio.state != "cancel":
            folio.action_cancel()

    def _channex_reconfirm(self, binding):
        """Confirm the folio again if cancelling cost it its state.

        Dropping the last reservation of a folio cancels the folio too, and the
        booking that arrives with the same message puts a live reservation back
        in it. Nothing recomputes the state of a folio, so this is the one place
        that can notice.
        """
        folio = binding.odoo_id
        if folio.state != "cancel":
            return
        if folio.reservation_ids.filtered(lambda r: r.state != "cancel"):
            folio.action_confirm()

    def _channex_context(self, records):
        """The OTA already sold the room: refusing the booking because Odoo
        thinks there is no availability loses it. And a booking arriving is not
        something to subscribe followers to."""
        return records.with_context(
            mail_create_nosubscribe=True,
            force_overbooking=True,
        )
