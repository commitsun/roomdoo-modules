from typing import Annotated

from fastapi import Depends

from odoo import _, api, models
from odoo.exceptions import MissingError

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv

from ..dependencies import legacy_input
from ..pms_api_rest_utils import pms_api_check_access, url_image_pms_api_rest
from ..router import legacy_route
from ..schemas.pms_agency import PmsAgencyInfo, PmsAgencySearchParam

SERVICE = "pms.agency.service"


@legacy_route("GET", ["/agencies/"], response_model=list[PmsAgencyInfo])
async def get_agencies(
    env: AuthenticatedEnv,
    agencies_search_param: Annotated[
        PmsAgencySearchParam, Depends(legacy_input(PmsAgencySearchParam))
    ],
):
    return env[SERVICE].get_agencies(agencies_search_param)


@legacy_route("GET", ["/agencies/{agency_id:int}"], response_model=PmsAgencyInfo)
async def get_agency(env: AuthenticatedEnv, agency_id: int):
    return env[SERVICE].get_agency(agency_id)


class PmsAgencyService(models.AbstractModel):
    _name = "pms.agency.service"
    _description = "Legacy PMS API service: agencies"

    @api.private
    def get_agencies(self, agencies_search_param):
        domain = [("is_agency", "=", True)]
        if agencies_search_param.otas:
            domain.append(("sale_channel_id.is_on_line", "=", True))
        if agencies_search_param.name:
            domain.append(("name", "like", agencies_search_param.name))
        result_agencies = []
        agencies = self.env["res.partner"].sudo().search(domain)
        pms_api_check_access(user=self.env.user, records=agencies)
        for agency in agencies:
            # field defined in pms_bookai (optional module)
            exclude_payment_reminders = bool(
                getattr(agency, "bookai_exclude_payment_reminders", False)
            )
            result_agencies.append(
                PmsAgencyInfo(
                    id=agency.id,
                    name=agency.name,
                    imageUrl=url_image_pms_api_rest(
                        "res.partner", agency.id, "image_128"
                    ),
                    saleChannelId=agency.sale_channel_id.id,
                    excludePaymentReminders=exclude_payment_reminders,
                )
            )
        return result_agencies

    @api.private
    def get_agency(self, agency_id):
        agency = (
            self.env["res.partner"]
            .sudo()
            .search(
                [
                    ("id", "=", agency_id),
                    ("is_agency", "=", True),
                ]
            )
        )
        if agency:
            pms_api_check_access(user=self.env.user, records=agency)
            PmsAgencieInfo = PmsAgencyInfo
            # field defined in pms_bookai (optional module)
            exclude_payment_reminders = bool(
                getattr(agency, "bookai_exclude_payment_reminders", False)
            )
            return PmsAgencieInfo(
                id=agency.id,
                name=agency.name if agency.name else None,
                imageUrl=url_image_pms_api_rest("res.partner", agency.id, "image_128"),
                saleChannelId=agency.sale_channel_id.id,
                excludePaymentReminders=exclude_payment_reminders,
            )
        else:
            raise MissingError(_("Agency not found"))
