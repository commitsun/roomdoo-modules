# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import logging
from datetime import timedelta

from odoo import api, fields, models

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
        """Whether the table of the counts is there. A server restarted with
        this code before the module is updated serves the details in full,
        counting nothing, instead of failing every one of them."""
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
        Counts it among the contacts of the user in the current hour."""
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
        hour = fields.Datetime.now().replace(minute=0, second=0, microsecond=0)
        reference = self._contact_reference(contact)
        cr = self.env.cr
        cr.execute(
            "SELECT masked FROM pms_api_contact_reveal "
            "WHERE user_id = %s AND hour = %s AND contact = %s",
            (user.id, hour, reference),
        )
        row = cr.fetchone()
        if row and not row[0]:
            return True
        cr.execute(
            "SELECT count(*) FROM pms_api_contact_reveal "
            "WHERE user_id = %s AND hour = %s AND NOT masked",
            (user.id, hour),
        )
        count = cr.fetchone()[0]
        two_factor = self._two_factor(user)
        limit = self._limit(two_factor)
        if mode == "log" or count < limit:
            self._record(user, hour, reference, masked=False)
            if mode == "log" and count == limit:
                self._warn(user, count + 1, limit, two_factor, mode)
            return True
        if self._record(user, hour, reference, masked=True) and not row:
            cr.execute(
                "SELECT count(*) FROM pms_api_contact_reveal "
                "WHERE user_id = %s AND hour = %s AND masked",
                (user.id, hour),
            )
            if cr.fetchone()[0] == 1:
                self._warn(user, count + 1, limit, two_factor, mode)
        return False

    @api.model
    def _record(self, user, hour, reference, masked):
        """Store that the user was shown the contact in this hour. Requests run
        at the same time never fail on it: the first one stores it. Returns
        whether a row was stored or turned from masked into shown."""
        self.env.cr.execute(
            """
            INSERT INTO pms_api_contact_reveal (user_id, hour, contact, masked)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (user_id, hour, contact) DO UPDATE SET masked = false
            WHERE pms_api_contact_reveal.masked AND NOT excluded.masked
            RETURNING id
            """,
            (user.id, hour, reference, masked),
        )
        return bool(self.env.cr.fetchone())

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
