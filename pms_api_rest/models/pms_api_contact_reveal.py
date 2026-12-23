# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import logging
from datetime import timedelta

import psycopg2

from odoo import api, fields, models
from odoo.modules import module as odoo_module

_logger = logging.getLogger(__name__)

# How the quota of contacts shown in full works: "off" counts nothing, "log"
# counts and warns in the log, never masking, and "enforce" also masks the
# details of the contacts past the limit until the hour is over.
PARAM_REVEAL_MODE = "pms_api_rest.contact_reveal_mode"
# Distinct contacts a user may see in full per hour, depending on whether the
# account has two-factor authentication. 0 means none at all.
PARAM_REVEAL_LIMIT_2FA = "pms_api_rest.contact_reveal_limit_2fa"
PARAM_REVEAL_LIMIT_NO_2FA = "pms_api_rest.contact_reveal_limit_no_2fa"
REVEAL_MODES = ("off", "log", "enforce")
DEFAULT_REVEAL_MODE = "log"
DEFAULT_REVEAL_LIMITS = {
    PARAM_REVEAL_LIMIT_2FA: 150,
    PARAM_REVEAL_LIMIT_NO_2FA: 20,
}
# The rows only serve the current hour; two days are kept to look into them.
KEEP_HOURS = 48
# Longest that counting a contact waits for a lock held by another
# transaction: past it, the details are shown in full and nothing is counted.
LOCK_TIMEOUT = "2s"
# Attributes of the API responses that carry contact details, and what hides
# each one; the lists hold items whose given attribute is the value.
MASKED_VALUES = {
    "partnerEmail": "mask_email",
    "email": "mask_email",
    "partnerPhone": "mask_phone",
    "phone": "mask_phone",
    "mobile": "mask_phone",
    "vatNumber": "mask_number",
    "fiscalIdNumber": "mask_number",
    "documentNumber": "mask_number",
}
MASKED_ITEMS = {
    "phones": ("number", "mask_phone"),
    "idNumbers": ("name", "mask_number"),
    "identificationDocuments": ("number", "mask_number"),
    "identificationDocument": ("number", "mask_number"),
}


class PmsApiContactReveal(models.Model):
    """Contacts whose details a user saw in full through the API, per hour.

    Listings only give hints of the contact details, so whoever wants them in
    bulk has to open contacts one at a time. This counts how many distinct ones
    each user opens in an hour, and past a limit, lower without two-factor
    authentication, warns in the log or masks the rest of the hour. Only the
    API endpoints that return the details of a contact count: neither the
    listings nor anything that does not come through the API (scheduled
    actions, RPC, reports)."""

    _name = "pms.api.contact.reveal"
    _description = "Contact shown in full by the PMS API"
    _log_access = False
    _order = "hour desc, id desc"

    user_id = fields.Many2one(
        comodel_name="res.users",
        required=True,
        index=True,
        ondelete="cascade",
    )
    hour = fields.Datetime(
        required=True,
        help="Start of the hour, in UTC, in which the contact was shown.",
    )
    contact = fields.Reference(
        selection=[
            ("res.partner", "Contact"),
            ("pms.folio", "Folio"),
            ("pms.checkin.partner", "Guest"),
        ],
        required=True,
        help="Contact shown, or the folio or the guest when they have none.",
    )
    masked = fields.Boolean(
        help="Shown with hints only: the user was over the limit.",
    )

    _sql_constraints = [
        (
            "contact_uniq",
            "unique(user_id, hour, contact)",
            "A contact is counted once per user and hour.",
        )
    ]

    @api.model
    def _mode(self):
        mode = self.env["ir.config_parameter"].sudo().get_param(PARAM_REVEAL_MODE)
        mode = (mode or DEFAULT_REVEAL_MODE).strip().lower()
        return mode if mode in REVEAL_MODES else DEFAULT_REVEAL_MODE

    @api.model
    def _limit(self, two_factor):
        key = PARAM_REVEAL_LIMIT_2FA if two_factor else PARAM_REVEAL_LIMIT_NO_2FA
        value = self.env["ir.config_parameter"].sudo().get_param(key)
        if value in (False, None, ""):
            return DEFAULT_REVEAL_LIMITS[key]
        try:
            return max(int(value), 0)
        except ValueError:
            return DEFAULT_REVEAL_LIMITS[key]

    @api.model
    def _two_factor(self, user):
        return "totp_enabled" in user._fields and bool(user.sudo().totp_enabled)

    @api.model
    def _counting(self):
        """Whether the counts can be kept. A server restarted with this code
        before the module is updated serves the details in full, counting
        nothing, instead of failing every one of them. Tests count only in the
        test mode of the registry, where the cursor of the counts shares their
        transaction: any other would neither see their records nor be rolled
        back with them."""
        if odoo_module.current_test and not self.pool.in_test_mode():
            return False
        if not getattr(self.pool, "_pms_api_contact_reveal_table", False):
            self.env.cr.execute("SELECT to_regclass(%s)", (self._table,))
            self.pool._pms_api_contact_reveal_table = bool(self.env.cr.fetchone()[0])
        return self.pool._pms_api_contact_reveal_table

    @api.model
    def _contact_reference(self, contact):
        """The contact a record stands for: a folio or a guest count as their
        contact when they have one, so that opening both counts once."""
        record = contact
        if contact._name != "res.partner" and "partner_id" in contact._fields:
            record = contact.partner_id or contact
        return f"{record._name},{record.id}"

    @api.model
    def reveal(self, contact):
        """Whether the current user may see in full the contact details of
        `contact`, a partner, a folio or a guest, in the response being built.
        Counts it among the contacts of the user in the current hour.

        The count is kept in a short transaction of its own, never in the one
        of the request: that one would hold the lock of the count until the
        whole request is over, and any other request of the user that shows
        the same contact would wait for it. When the count cannot be kept at
        once, the details are shown in full and nothing is counted."""
        if not contact:
            return True
        mode = self._mode()
        if (
            mode == "off"
            or not self._counting()
            or self.env["pms.api.listing.limits"].contact_exempt()
        ):
            return True
        user = self.env.user
        two_factor = self._two_factor(user)
        limit = self._limit(two_factor)
        hour = fields.Datetime.now().replace(minute=0, second=0, microsecond=0)
        reference = self._contact_reference(contact)
        try:
            with self.pool.cursor() as cr:
                if not self.pool.in_test_mode():
                    # A count of the same contact committed meanwhile by
                    # another request is then seen, not a serialization error
                    cr.execute(
                        "SET TRANSACTION ISOLATION LEVEL READ COMMITTED",
                        log_exceptions=False,
                    )
                timeout = self._lock_timeout(cr, LOCK_TIMEOUT)
                shown, count = self._count(cr, user.id, hour, reference, mode, limit)
                # Under tests the cursor shares the transaction of the test,
                # which keeps its own timeout
                self._lock_timeout(cr, timeout)
        except psycopg2.Error as error:
            _logger.warning(
                "contact reveal quota not counted: user=%s contact=%s error=%s",
                user.id,
                reference,
                type(error).__name__,
            )
            return True
        if count:
            self._warn(user, count, limit, two_factor, mode)
        return shown

    @api.model
    def _lock_timeout(self, cr, timeout):
        """Set the lock timeout of the transaction of `cr`; returns the one it
        had."""
        cr.execute(
            "SELECT current_setting('lock_timeout'), "
            "set_config('lock_timeout', %s, true)",
            (timeout,),
            log_exceptions=False,
        )
        return cr.fetchone()[0]

    @api.model
    def _count(self, cr, user_id, hour, reference, mode, limit):
        """Count the contact `reference` among those of the user in `hour`, on
        the cursor `cr`. Returns whether it is shown in full and, when it is
        the first one past the limit in this mode, the count to warn about."""
        cr.execute(
            "SELECT masked FROM pms_api_contact_reveal "
            "WHERE user_id = %s AND hour = %s AND contact = %s",
            (user_id, hour, reference),
            log_exceptions=False,
        )
        row = cr.fetchone()
        if row and not row[0]:
            return True, None
        cr.execute(
            "SELECT count(*) FROM pms_api_contact_reveal "
            "WHERE user_id = %s AND hour = %s AND NOT masked",
            (user_id, hour),
            log_exceptions=False,
        )
        count = cr.fetchone()[0]
        if mode == "log" or count < limit:
            self._record(cr, user_id, hour, reference, masked=False)
            return True, (count + 1 if mode == "log" and count == limit else None)
        if self._record(cr, user_id, hour, reference, masked=True) and not row:
            cr.execute(
                "SELECT count(*) FROM pms_api_contact_reveal "
                "WHERE user_id = %s AND hour = %s AND masked",
                (user_id, hour),
                log_exceptions=False,
            )
            if cr.fetchone()[0] == 1:
                return False, count + 1
        return False, None

    @api.model
    def _record(self, cr, user_id, hour, reference, masked):
        """Store on the cursor `cr` that the user was shown the contact in this
        hour. Requests run at the same time never fail on it: the first one
        stores it. Returns whether a row was stored or turned from masked into
        shown."""
        cr.execute(
            """
            INSERT INTO pms_api_contact_reveal (user_id, hour, contact, masked)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (user_id, hour, contact) DO UPDATE SET masked = false
            WHERE pms_api_contact_reveal.masked AND NOT excluded.masked
            RETURNING id
            """,
            (user_id, hour, reference, masked),
            log_exceptions=False,
        )
        return bool(cr.fetchone())

    @api.model
    def _warn(self, user, count, limit, two_factor, mode):
        # One line per user and hour, in a stable format for whoever watches
        # the log
        _logger.warning(
            "contact reveal quota exceeded: user=%s count=%s limit=%s "
            "two_factor=%s mode=%s",
            user.id,
            count,
            limit,
            two_factor,
            mode,
        )

    @api.model
    def shown(self, response, contact, **extra):
        """The response as the current user may get it: with hints of the
        contact details of `contact` when they are past their limit. `extra`
        names further attributes of the response that hold contact details,
        with the method of pms.api.listing.limits that hides each one."""
        if not self.reveal(contact):
            self.mask_response(response, **extra)
        return response

    @api.model
    def shown_checkin_partners(self, infos):
        """The check-in guests of the legacy API, each one as `shown` gives
        it."""
        guests = self.env["pms.checkin.partner"].sudo()
        return [self.shown(info, guests.browse(info.id)) for info in infos]

    @api.model
    def mask_response(self, response, **extra):
        """Replace with hints the contact details that a response of either API
        carries, by the name of the attribute that holds each one."""
        limits = self.env["pms.api.listing.limits"]
        for name, mask in dict(MASKED_VALUES, **extra).items():
            value = getattr(response, name, None)
            if value and isinstance(value, str):
                setattr(response, name, getattr(limits, mask)(value))
        for name, (attribute, mask) in MASKED_ITEMS.items():
            items = getattr(response, name, None)
            if not items:
                continue
            for item in items if isinstance(items, list) else [items]:
                value = getattr(item, attribute, None)
                if value and isinstance(value, str):
                    setattr(item, attribute, getattr(limits, mask)(value))
        return response

    @api.autovacuum
    def _gc_contact_reveals(self):
        """Drop the rows of the hours that no longer count."""
        if not self._counting():
            return
        oldest = fields.Datetime.now() - timedelta(hours=KEEP_HOURS)
        self.env.cr.execute(
            "DELETE FROM pms_api_contact_reveal WHERE hour < %s", (oldest,)
        )
