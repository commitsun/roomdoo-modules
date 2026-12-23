# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import ipaddress
import re

from odoo import _, api, models
from odoo.exceptions import ValidationError
from odoo.http import request

# System parameters with the limits of the listing endpoints; 0 switches one off.
PARAM_MAX_PAGE_SIZE = "pms_api_rest.listing_max_page_size"
PARAM_MAX_DAYS = "pms_api_rest.listing_max_days"
PARAM_MAX_UNPAGED = "pms_api_rest.listing_max_unpaged"
PARAM_MAX_UNPAGED_RESERVATIONS = "pms_api_rest.listing_max_unpaged_reservations"
# Addresses or networks, separated by commas, of the integrations that read in
# bulk on purpose: the date range and the unpaged bounds do not apply to them.
PARAM_LIMITS_EXEMPT_ADDRESSES = "pms_api_rest.listing_limits_exempt_addresses"
# Contact details of the guests in listings: masked unless the first parameter
# is 0. The second one names, separated by commas, the logins that keep getting
# the full values, and the third one the addresses or networks they must call
# from: a login alone is not enough, so a stolen password is not either.
PARAM_MASK_CONTACT = "pms_api_rest.listing_mask_contact"
PARAM_MASK_CONTACT_EXEMPT = "pms_api_rest.listing_mask_contact_exempt"
PARAM_MASK_CONTACT_EXEMPT_ADDRESSES = (
    "pms_api_rest.listing_mask_contact_exempt_addresses"
)
# What a masked value carries in place of the hidden part. No real phone or
# email does, which is how a hint is told apart when a client sends it back.
MASK = "***"
# Where a phone, an email, a VAT or an identity document number comes in the
# data that API clients send.
CONTACT_INPUTS = (
    "partnerEmail",
    "partnerPhone",
    "email",
    "mobile",
    "phone",
    "vatNumber",
    "documentNumber",
    "document_number",
)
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
    def _client_address(self):
        """Address the current request comes from; behind a proxy, the one the
        proxy reports. None outside a request."""
        return request.httprequest.remote_addr if request else None

    @api.model
    def _called_from(self, key):
        """Whether the current request comes from one of the addresses or
        networks that the parameter lists."""
        try:
            address = ipaddress.ip_address(self._client_address() or "")
        except ValueError:
            return False
        listed = self.env["ir.config_parameter"].sudo().get_param(key) or ""
        for entry in listed.split(","):
            try:
                if address in ipaddress.ip_network(entry.strip(), strict=False):
                    return True
            except ValueError:
                continue
        return False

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
        if (
            maximum
            and date_from
            and date_to
            and (date_to - date_from).days > maximum
            and not self._called_from(PARAM_LIMITS_EXEMPT_ADDRESSES)
        ):
            raise ValidationError(
                _("The date range cannot exceed %(maximum)s days.", maximum=maximum)
            )

    @api.model
    def check_unpaged_count(self, count, limit, key=PARAM_MAX_UNPAGED):
        maximum = self._limit(key)
        if (
            maximum
            and not limit
            and count > maximum
            and not self._called_from(PARAM_LIMITS_EXEMPT_ADDRESSES)
        ):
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
        in the exemption parameter get the full values, and only when they call
        from one of the addresses listed for them."""
        get_param = self.env["ir.config_parameter"].sudo().get_param
        switch = (get_param(PARAM_MASK_CONTACT) or "1").strip().lower()
        if switch in ("0", "false", "no"):
            return False
        return not self.contact_exempt()

    @api.model
    def contact_exempt(self):
        """Whether the current user is one of the logins that get the contact
        details in full, calling from one of the addresses listed for them."""
        get_param = self.env["ir.config_parameter"].sudo().get_param
        exempt = {
            login.strip()
            for login in (get_param(PARAM_MASK_CONTACT_EXEMPT) or "").split(",")
            if login.strip()
        }
        return self.env.user.login in exempt and self._called_from(
            PARAM_MASK_CONTACT_EXEMPT_ADDRESSES
        )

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
    def mask_number(self, number):
        """VAT and identity document numbers get the hint of a phone: `***678`,
        only the last three digits."""
        return self.mask_phone(number)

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
    def kept_hint(self, value, stored, mask):
        """Whether `value`, a contact detail that a client sends to be stored,
        is the hint that `mask` gives of the `stored` one: the client sends
        back what a masked response gave it, so the stored value must stay. A
        value that is not a hint is a new one, to be stored. Any other hint
        can never be stored, and keeping the stored value instead would drop
        what the user typed without a word: it is refused."""
        if not self.is_masked(value):
            return False
        if stored and value.strip().casefold() == mask(stored).casefold():
            return True
        raise ValidationError(
            _(
                "%(value)s is masked: type the full value to change it, or leave "
                "it as it was.",
                value=value,
            )
        )

    @api.model
    def check_no_masked_address(self, addresses):
        if any(self.is_masked(address) for address in addresses or []):
            raise ValidationError(
                _(
                    "An email address is masked, as listings give them: open "
                    "the folio again to get the full address."
                )
            )
