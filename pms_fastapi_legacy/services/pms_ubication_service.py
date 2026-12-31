from typing import Annotated

from fastapi import Depends

from odoo import api, models

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv

from ..dependencies import legacy_input
from ..pms_api_rest_utils import pms_api_check_access
from ..router import legacy_route
from ..schemas.pms_ubication import PmsUbicationInfo, PmsUbicationSearchParam

SERVICE = "pms.ubication.service"


@legacy_route("GET", ["/ubications/"], response_model=list[PmsUbicationInfo])
async def get_ubications(
    env: AuthenticatedEnv,
    ubication_search_param: Annotated[
        PmsUbicationSearchParam, Depends(legacy_input(PmsUbicationSearchParam))
    ],
):
    return env[SERVICE].get_ubications(ubication_search_param)


class PmsUbicationService(models.AbstractModel):
    _name = "pms.ubication.service"
    _description = "Legacy PMS API service: ubications"

    @api.private
    def get_ubications(self, ubication_search_param):
        if ubication_search_param.pmsPropertyIds:
            ubications = (
                self.env["pms.room"]
                .sudo()
                .search(
                    [("pms_property_id", "in", ubication_search_param.pmsPropertyIds)]
                )
                .mapped("ubication_id")
            )
        else:
            ubications = (
                self.env["pms.ubication"]
                .sudo()
                .search([("pms_property_ids", "=", False)])
            )
        pms_api_check_access(user=self.env.user, records=ubications)
        result_ubications = []
        for ubication in ubications:
            result_ubications.append(
                PmsUbicationInfo(
                    id=ubication.id,
                    name=ubication.name,
                    pmsPropertyIds=ubication.pms_property_ids.mapped("id"),
                )
            )
        return result_ubications
