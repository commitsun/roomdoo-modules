# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""Register on the folio what the OTA says it already charged the guest."""

from odoo import Command, _, fields, models
from odoo.exceptions import UserError
from odoo.tools.misc import formatLang

from ..booking_revision.booking_revision import _channex_cancels
from ..common.ota_payment import PAYMENT_COLLECT, ota_payment_values


class ChannelChannexPmsFolio(models.Model):
    _inherit = "channel.channex.pms.folio"

    channex_channel_id = fields.Many2one(
        comodel_name="channel.channex.channel",
        string="Channex Channel",
        readonly=True,
        ondelete="set null",
        help="The channel that sold the booking, as its last message says.",
    )
    # What the booking says, as mapped from its last message that was not a
    # cancellation (see common.ota_payment.ota_payment_values)
    payment_collect = fields.Selection(
        selection=PAYMENT_COLLECT,
        string="Collected by",
        readonly=True,
        copy=False,
        help="Who charges the guest, as the booking says. Empty when Channex "
        "does not say, which usually means the property.",
    )
    ota_paid_amount = fields.Float(
        string="Paid at the OTA",
        digits="Account",
        readonly=True,
        copy=False,
        help="What the OTA says it charged the guest for the whole booking. "
        "Zero when the property collects.",
    )
    ota_payment_currency = fields.Char(
        string="OTA Payment Currency",
        readonly=True,
        copy=False,
        help="Currency (ISO code) of the amount the OTA reports.",
    )
    # What this sync did
    ota_paid_registered = fields.Float(
        string="Registered from the OTA",
        digits="Account",
        readonly=True,
        copy=False,
        help="Total registered automatically on this folio from what the OTA "
        "says it charged. It never decreases, so payments cancelled or edited "
        "by the staff are never registered again.",
    )
    ota_payment_ids = fields.Many2many(
        comodel_name="account.payment",
        relation="channel_channex_pms_folio_payment_rel",
        column1="binding_id",
        column2="payment_id",
        string="OTA Payments",
        readonly=True,
        copy=False,
        help="Payments registered automatically from what the OTA says it " "charged.",
    )
    ota_payment_notes = fields.Json(
        readonly=True,
        copy=False,
        help="Technical field: last value of every kind of OTA payment note "
        "posted on the folio, so that new messages do not repeat them.",
    )

    # -- entry points -------------------------------------------------------

    def _channex_registers_ota_payments(self):
        """Whether the channel of the booking is set up to register them."""
        self.ensure_one()
        return bool(self.channex_channel_id.register_ota_payments)

    def _channex_sync_ota_payments(self, cancelled_now=False):
        """Register on the folio what the OTA says it charged the guest.

        Run after every message of the booking is applied, with
        ``cancelled_now`` telling whether that message cancelled the folio. It
        only registers the increase of the amount over what it already
        registered (``ota_paid_registered``, which never decreases), and it
        never cancels, edits nor refunds a payment: whatever it cannot do
        safely is left to the staff, with a note on the folio.
        """
        self.ensure_one()
        if not self._channex_registers_ota_payments():
            return
        folio = self.odoo_id
        binding = self.with_context(lang=self._ota_payment_lang(folio))
        if folio.state != "cancel":
            # A later cancellation of the booking must be noted again.
            binding._forget_ota_payment_notes("cancelled", "cancelled_unpaid")
        if binding._hold_foreign_currency_ota_payment(
            folio
        ) or binding._hold_cancelled_ota_payment(folio, cancelled_now):
            return
        amount = binding._ota_payment_amount_to_register(folio)
        if not amount or binding._hold_ota_payment_on_manual_payments(folio):
            return
        binding._register_ota_payment(folio, amount)

    def action_channex_read_ota_payment(self):
        """Ask Channex what the booking says now about its payment, and
        register it.

        For the bookings taken in before their channel was set up to register
        payments, which would otherwise wait for their next message. The
        booking is only read here, never taken in: that is what the feed is
        for, and the only way the Channex certification accepts.
        """
        Channel = self.env["channel.channex.channel"]
        for binding in self:
            with binding.backend_id.work_on("channel.channex.booking.revision") as work:
                booking = work.component(usage="backend.adapter").booking(
                    binding.external_id
                )
            if not booking:
                raise UserError(
                    _("Channex no longer holds booking %s.") % binding.external_id
                )
            channel = Channel._channex_find(
                binding.backend_id, booking.get("channel_id")
            )
            values = {"channex_channel_id": channel.id} if channel else {}
            if not _channex_cancels(booking):
                values.update(ota_payment_values(booking))
            binding.with_context(connector_no_export=True).write(values)
            if not binding._channex_registers_ota_payments():
                raise UserError(
                    _(
                        "The channel of folio %s does not register the payments "
                        "the OTA collects. Tick it in the channels of the "
                        "Channex backend first."
                    )
                    % binding.odoo_id.name
                )
            binding._channex_sync_ota_payments()
        return True

    # -- rules ----------------------------------------------------------------
    # Every _hold_* method returns True when the payment must not be
    # registered, after leaving a note on the folio when the staff has to know
    # it. They run on the binding in the language of the property.

    def _hold_foreign_currency_ota_payment(self, folio):
        currency = self.ota_payment_currency
        if not currency or currency == folio.currency_id.name:
            return False
        paid = self.ota_paid_amount
        if paid > 0:
            self._post_ota_payment_note(
                folio,
                "currency",
                f"{currency} {self._ota_payment_note_key(paid)}",
                _(
                    "%(channel)s reports %(amount)s charged to the guest, but "
                    "the folio is in %(folio_currency)s. It has not been "
                    "registered automatically.",
                    channel=self._ota_payment_channel_name(),
                    amount=self._format_ota_payment_amount(folio, paid),
                    folio_currency=folio.currency_id.name,
                ),
            )
        return True

    def _hold_cancelled_ota_payment(self, folio, cancelled_now):
        """No payment is ever registered on a cancelled folio, and what was
        registered is kept: the penalty and the refund are up to the staff.
        """
        if folio.state != "cancel":
            return False
        paid = self.ota_paid_amount
        registered = self.ota_paid_registered
        channel = self._ota_payment_channel_name()
        if cancelled_now and registered > 0:
            self._post_ota_payment_note(
                folio,
                "cancelled",
                self._ota_payment_note_key(registered),
                _(
                    "Booking cancelled in %(channel)s, which had charged "
                    "%(amount)s to the guest. The payment registered "
                    "automatically is kept and no refund has been registered: "
                    "review the cancellation penalty and the refund.",
                    channel=channel,
                    amount=self._format_ota_payment_amount(folio, registered),
                ),
            )
        elif not registered and paid > 0:
            self._post_ota_payment_note(
                folio,
                "cancelled_unpaid",
                self._ota_payment_note_key(paid),
                _(
                    "Booking cancelled in %(channel)s, which had charged "
                    "%(amount)s to the guest. The folio is cancelled, so the "
                    "payment has not been registered automatically: review the "
                    "cancellation penalty and the refund.",
                    channel=channel,
                    amount=self._format_ota_payment_amount(folio, paid),
                ),
            )
        return True

    def _ota_payment_amount_to_register(self, folio):
        """What the OTA says it charged and was not registered yet (0.0 when
        nothing). Payments only go up: when the OTA reports less than what was
        registered, the staff reviews it.
        """
        currency = folio.currency_id
        paid = self.ota_paid_amount
        registered = self.ota_paid_registered
        amount = currency.round(paid - registered)
        if currency.compare_amounts(amount, 0.0) > 0:
            return amount
        if currency.compare_amounts(paid, registered) < 0:
            self._post_ota_payment_note(
                folio,
                "lower",
                self._ota_payment_note_key(paid),
                _(
                    "%(channel)s now reports %(amount)s charged to the guest, "
                    "less than the %(registered)s registered automatically. "
                    "Refunds are not registered automatically: review the "
                    "payments.",
                    channel=self._ota_payment_channel_name(),
                    amount=self._format_ota_payment_amount(folio, paid),
                    registered=self._format_ota_payment_amount(folio, registered),
                ),
            )
        return 0.0

    def _hold_ota_payment_on_manual_payments(self, folio):
        """Until it registers its first payment, the sync steps aside when the
        staff already registered payments on the folio by hand, so the money
        the OTA collected is never registered twice.
        """
        if self.ota_paid_registered > 0:
            return False
        folio_sudo = folio.sudo()
        manual_payments = (
            folio_sudo.payment_ids.filtered(
                lambda pay: pay.state == "posted" and pay.payment_type == "inbound"
            )
            - self.sudo().ota_payment_ids
        )
        cash_payments = folio_sudo.statement_line_ids.filtered(
            lambda line: line.amount > 0
        )
        if not manual_payments and not cash_payments:
            return False
        paid = self.ota_paid_amount
        self._post_ota_payment_note(
            folio,
            "manual",
            self._ota_payment_note_key(paid),
            _(
                "%(channel)s reports %(amount)s charged to the guest. The folio "
                "already has payments registered by hand, so it has not been "
                "registered automatically to avoid a duplicate.",
                channel=self._ota_payment_channel_name(),
                amount=self._format_ota_payment_amount(folio, paid),
            ),
        )
        return True

    def _register_ota_payment(self, folio, amount):
        """Register ``amount`` on the folio in the payment method of the
        channel. The full amount is registered even if it exceeds the folio
        total (the money was charged): a note warns about it.
        """
        payments = self.env["account.payment"].sudo()
        channel = self._ota_payment_channel_name()
        before = payments.search([("folio_ids", "in", folio.ids)])
        code = next(
            (c for c in folio.reservation_ids.mapped("ota_reservation_code") if c), ""
        )
        folio.do_payment(
            self.channex_channel_id.payment_method_line_id,
            self.env.user,
            amount,
            folio,
            partner=folio.partner_id,
            date=fields.Date.context_today(
                folio.with_context(tz=folio.pms_property_id.tz)
            ),
            ref=f"{channel} {code}".strip(),
        )
        new_payments = payments.search(
            [("folio_ids", "in", folio.ids), ("id", "not in", before.ids)]
        )
        currency = folio.currency_id
        self.write(
            {
                "ota_paid_registered": currency.round(
                    self.ota_paid_registered + amount
                ),
                "ota_payment_ids": [Command.link(pay.id) for pay in new_payments],
            }
        )
        # A later failure must be noted again, even if it is the same one.
        self._forget_ota_payment_notes("error")
        paid = self.ota_paid_amount
        self._post_ota_payment_note(
            folio,
            "registered",
            None,
            _(
                "%(channel)s reports %(paid)s charged to the guest: payment of "
                "%(amount)s registered automatically.",
                channel=channel,
                paid=self._format_ota_payment_amount(folio, paid),
                amount=self._format_ota_payment_amount(folio, amount),
            ),
        )
        if currency.compare_amounts(paid, folio.amount_total) > 0:
            self._post_ota_payment_note(
                folio,
                "exceeds",
                self._ota_payment_note_key(paid),
                _(
                    "The amount the OTA charged (%(amount)s) exceeds the folio "
                    "total (%(total)s): it probably includes extras that are "
                    "not in the folio.",
                    amount=self._format_ota_payment_amount(folio, paid),
                    total=formatLang(
                        self.env, folio.amount_total, currency_obj=currency
                    ),
                ),
            )

    def _channex_notify_ota_payment_error(self, error):
        """Leave on the folio the reason why the sync failed (once per reason)."""
        self.ensure_one()
        folio = self.odoo_id
        binding = self.with_context(lang=self._ota_payment_lang(folio))
        reason = str(error) or repr(error)
        binding._post_ota_payment_note(
            folio,
            "error",
            reason[:200],
            _(
                "The amount %(channel)s reports as charged to the guest could "
                "not be registered automatically (%(error)s). Review the "
                "payments of the folio.",
                channel=binding._ota_payment_channel_name(),
                error=reason,
            ),
        )

    # -- helpers --------------------------------------------------------------

    def _ota_payment_channel_name(self):
        channel = self.channex_channel_id
        return channel.agency_id.name or channel.title or _("The OTA")

    def _ota_payment_lang(self, folio):
        return (
            folio.pms_property_id.lang
            or folio.company_id.partner_id.lang
            or self.env.lang
        )

    def _format_ota_payment_amount(self, folio, amount):
        currency = folio.currency_id
        code = self.ota_payment_currency
        if not code or code == currency.name:
            return formatLang(self.env, amount, currency_obj=currency)
        return f"{formatLang(self.env, amount)} {code}"

    def _ota_payment_note_key(self, amount):
        return f"{amount:.2f}"

    def _post_ota_payment_note(self, folio, kind, key, body):
        """Post ``body`` as a note on the folio, once per ``kind`` and ``key``.

        A note of a kind is posted again only when its key (the amount it is
        about) changes, so new messages do not repeat it. With ``key`` None the
        note is always posted.
        """
        if key is not None:
            notes = dict(self.ota_payment_notes or {})
            if notes.get(kind) == key:
                return
            notes[kind] = key
            self.ota_payment_notes = notes
        folio.sudo().message_post(
            body=body,
            subtype_id=self.env.ref("mail.mt_note").id,
            email_from=self.env.user.partner_id.email_formatted
            or folio.pms_property_id.email_formatted,
        )

    def _forget_ota_payment_notes(self, *kinds):
        notes = dict(self.ota_payment_notes or {})
        if any(kind in notes for kind in kinds):
            for kind in kinds:
                notes.pop(kind, None)
            self.ota_payment_notes = notes or False
