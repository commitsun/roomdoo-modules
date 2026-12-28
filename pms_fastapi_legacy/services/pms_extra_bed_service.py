from typing import Annotated

from fastapi import Depends

from odoo import _, api, models
from odoo.exceptions import ValidationError

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv

from ..dependencies import legacy_input
from ..pms_api_rest_utils import pms_api_check_access
from ..router import legacy_route
from ..schemas.pms_extra_bed import PmsExtraBedInfo, PmsExtraBedSearchParam

SERVICE = "pms.extra.beds.service"


@legacy_route("GET", ["/extra-beds/"], response_model=list[PmsExtraBedInfo])
async def get_extra_beds(
    env: AuthenticatedEnv,
    extra_beds_search_param: Annotated[
        PmsExtraBedSearchParam, Depends(legacy_input(PmsExtraBedSearchParam))
    ],
):
    return env[SERVICE].get_extra_beds(extra_beds_search_param)


class PmsExtraBedService(models.AbstractModel):
    _name = "pms.extra.beds.service"
    _description = "Legacy PMS API service: extra-beds"

    @api.private
    def get_extra_beds(self, extra_beds_search_param):
        domain = [("is_extra_bed", "=", True)]
        if extra_beds_search_param.name:
            domain.append(("name", "like", extra_beds_search_param.name))
        property_obj = None
        if extra_beds_search_param.pmsPropertyId:
            domain.extend(
                [
                    "|",
                    ("pms_property_ids", "in", extra_beds_search_param.pmsPropertyId),
                    ("pms_property_ids", "=", False),
                ]
            )
            property_obj = (
                self.env["pms.property"]
                .sudo()
                .search([("id", "=", extra_beds_search_param.pmsPropertyId)])
            )
        if not property_obj:
            raise ValidationError(
                _(
                    "Property not found or not specified. "
                    "Please provide a valid property ID."
                )
            )

        result_extra_beds = []
        PmsExtraBed = PmsExtraBedInfo
        beds = (
            self.env["product.product"]
            .sudo()
            .with_context(property=property_obj.id)
            .search(domain)
        )
        pms_api_check_access(user=self.env.user, records=beds)
        for bed in beds:
            avail = -1
            if extra_beds_search_param.dateFrom and extra_beds_search_param.dateTo:
                qty_for_day = (
                    self.env["pms.service.line"]
                    .sudo()
                    ._read_group(
                        [
                            ("product_id", "=", bed.id),
                            ("date", ">=", extra_beds_search_param.dateFrom),
                            ("date", "<=", extra_beds_search_param.dateTo),
                            ("cancel_discount", "=", 0),
                        ],
                        groupby=["date:day"],
                        aggregates=["day_qty:sum"],
                    )
                )
                max_daily_used = (
                    max(day_qty for _day, day_qty in qty_for_day) if qty_for_day else 0
                )

                avail = bed.daily_limit - max_daily_used
                # Avoid send negative values in avail
                avail = avail if avail >= 0 else 0

            result_extra_beds.append(
                PmsExtraBed(
                    id=bed.id,
                    name=bed.name,
                    dailyLimitConfig=bed.daily_limit,
                    dailyLimitAvail=avail,
                )
            )

        return result_extra_beds
