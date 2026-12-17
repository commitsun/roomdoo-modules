# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import re

from odoo import _, api, models
from odoo.exceptions import ValidationError

# System parameters with the limits of the listing endpoints; 0 switches one off.
PARAM_MAX_PAGE_SIZE = "pms_api_rest.listing_max_page_size"
PARAM_MAX_DAYS = "pms_api_rest.listing_max_days"
PARAM_MAX_UNPAGED = "pms_api_rest.listing_max_unpaged"
PARAM_MAX_UNPAGED_RESERVATIONS = "pms_api_rest.listing_max_unpaged_reservations"
# Contact details of the guests in listings: masked unless the first parameter
# is 0; the second one names, separated by commas, the logins that keep getting
# the full values.
PARAM_MASK_CONTACT = "pms_api_rest.listing_mask_contact"
PARAM_MASK_CONTACT_EXEMPT = "pms_api_rest.listing_mask_contact_exempt"
# What a masked value carries in place of the hidden part. No real phone or
# email does, which is how a hint is told apart when a client sends it back.
MASK = "***"
# Where a phone or an email comes in the data that API clients send.
CONTACT_INPUTS = ("partnerEmail", "partnerPhone", "email", "mobile", "phone")
DEFAULT_LIMITS = {
    PARAM_MAX_PAGE_SIZE: 1000,
    PARAM_MAX_DAYS: 93,
    PARAM_MAX_UNPAGED: 2000,
    # Integrations read reservations without pages: off until they page.
    PARAM_MAX_UNPAGED_RESERVATIONS: 0,
}


class PmsApiListingLimits(models.AbstractModel):
    """Bounds on what a single request to a listing endpoint can return, so that
    one account cannot pull a whole hotel in a handful of calls. A request out
    of bounds gets an explicit error (HTTP 400), never a silently shorter list.
    """

    _name = "pms.api.listing.limits"
    _description = "PMS API listing limits"

    @api.model
    def _limit(self, key):
        value = self.env["ir.config_parameter"].sudo().get_param(key)
        if value in (False, None, ""):
            return DEFAULT_LIMITS[key]
        try:
            return int(value)
        except ValueError:
            return DEFAULT_LIMITS[key]

    @api.model
    def check_page_size(self, limit):
        maximum = self._limit(PARAM_MAX_PAGE_SIZE)
        if maximum and limit and limit > maximum:
            raise ValidationError(
                _("The page size cannot exceed %(maximum)s records.", maximum=maximum)
            )

    @api.model
    def check_date_range(self, date_from, date_to):
        maximum = self._limit(PARAM_MAX_DAYS)
        if maximum and date_from and date_to and (date_to - date_from).days > maximum:
            raise ValidationError(
                _("The date range cannot exceed %(maximum)s days.", maximum=maximum)
            )

    @api.model
    def check_unpaged_count(self, count, limit, key=PARAM_MAX_UNPAGED):
        maximum = self._limit(key)
        if maximum and not limit and count > maximum:
            raise ValidationError(
                _(
                    "Too many records (%(count)s) to send at once: request them "
                    "in pages with limit and offset.",
                    count=count,
                )
            )

    @api.model
    def contact_is_masked(self):
        """Whether listings keep the contact details of the guests away from the
        current user. On unless the parameter switches it off; the logins named
        in the exemption parameter always get the full values."""
        get_param = self.env["ir.config_parameter"].sudo().get_param
        switch = (get_param(PARAM_MASK_CONTACT) or "1").strip().lower()
        if switch in ("0", "false", "no"):
            return False
        exempt = {
            login.strip()
            for login in (get_param(PARAM_MASK_CONTACT_EXEMPT) or "").split(",")
            if login.strip()
        }
        return self.env.user.login not in exempt

    @api.model
    def mask_email(self, email):
        """`ma***@example.org`: enough to recognise a guest, not to write to."""
        if not email:
            return email
        masked = []
        for address in re.split(r"[,;\s]+", email.strip()):
            if not address:
                continue
            local, at, domain = address.rpartition("@")
            masked.append(f"{local[:2]}{MASK}@{domain}" if at else MASK)
        return ", ".join(masked)

    @api.model
    def mask_phone(self, phone):
        """`***412`: only the last three digits."""
        if not phone:
            return phone
        digits = re.sub(r"\D", "", phone)
        return f"{MASK}{digits[-3:]}" if len(digits) > 3 else MASK

    @api.model
    def listed_contact(self, folio, masked):
        """Phone and email of a folio as a listing gives them: only a hint of
        each when the listing is masked for the current user."""
        phone, email = folio.mobile, folio.email
        if masked:
            phone, email = self.mask_phone(phone), self.mask_email(email)
        return phone or None, email or None

    @api.model
    def is_masked(self, value):
        return isinstance(value, str) and MASK in value

    @api.model
    def forget_masked_contact(self, *infos):
        """Drop from the incoming data the contact details that a client sends
        back just as a masked listing gave them. They are not new values, and
        storing them would erase the real ones."""
        for info in infos:
            for name in CONTACT_INPUTS:
                if self.is_masked(getattr(info, name, None)):
                    setattr(info, name, None)

    @api.model
    def without_masked_contact(self, vals):
        """The values to write without the phones and emails that are hints of
        a masked listing, so that whatever is stored stays."""
        return {
            name: value
            for name, value in vals.items()
            if not (name in CONTACT_INPUTS and self.is_masked(value))
        }

    @api.model
    def check_no_masked_address(self, addresses):
        if any(self.is_masked(address) for address in addresses or []):
            raise ValidationError(
                _(
                    "An email address is masked, as listings give them: open "
                    "the folio again to get the full address."
                )
            )
