# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo import _, api, models
from odoo.exceptions import ValidationError

# System parameters with the limits of the listing endpoints; 0 switches one off.
PARAM_MAX_PAGE_SIZE = "pms_api_rest.listing_max_page_size"
PARAM_MAX_DAYS = "pms_api_rest.listing_max_days"
PARAM_MAX_UNPAGED = "pms_api_rest.listing_max_unpaged"
PARAM_MAX_UNPAGED_RESERVATIONS = "pms_api_rest.listing_max_unpaged_reservations"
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
