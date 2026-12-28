from typing import Annotated

from fastapi import Depends

from odoo import _, api, models
from odoo.exceptions import MissingError

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv

from ..dependencies import legacy_input
from ..pms_api_rest_utils import pms_api_check_access
from ..router import legacy_route
from ..schemas.pms_amenity_type import PmsAmenityTypeInfo, PmsAmenityTypeSearchParam

SERVICE = "pms.amenity.type.service"


@legacy_route("GET", ["/amenity-types/"], response_model=list[PmsAmenityTypeInfo])
async def get_amenity_types(
    env: AuthenticatedEnv,
    amenity_types_search_param: Annotated[
        PmsAmenityTypeSearchParam, Depends(legacy_input(PmsAmenityTypeSearchParam))
    ],
):
    return env[SERVICE].get_amenity_types(amenity_types_search_param)


@legacy_route(
    "GET", ["/amenity-types/{amenity_type_id:int}"], response_model=PmsAmenityTypeInfo
)
async def get_amenity_type(env: AuthenticatedEnv, amenity_type_id: int):
    return env[SERVICE].get_amenity_type(amenity_type_id)


class PmsAmenityTypeService(models.AbstractModel):
    _name = "pms.amenity.type.service"
    _description = "Legacy PMS API service: amenity-types"

    @api.private
    def get_amenity_types(self, amenity_types_search_param):
        domain = []
        if amenity_types_search_param.name:
            domain.append(("name", "like", amenity_types_search_param.name))
        if amenity_types_search_param.pmsPropertyId:
            domain.extend(
                [
                    "|",
                    (
                        "pms_property_ids",
                        "in",
                        amenity_types_search_param.pmsPropertyId,
                    ),
                    ("pms_property_ids", "=", False),
                ]
            )

        result_amenity_types = []
        amenity_types = self.env["pms.amenity.type"].sudo().search(domain)
        pms_api_check_access(user=self.env.user, records=amenity_types)
        for amenity_type in amenity_types:
            result_amenity_types.append(
                PmsAmenityTypeInfo(
                    id=amenity_type.id,
                    name=amenity_type.name,
                )
            )
        return result_amenity_types

    @api.private
    def get_amenity_type(self, amenity_type_id):
        amenity_type = self.env["pms.amenity.type"].sudo().browse(amenity_type_id)
        if not amenity_type.exists():
            raise MissingError(_("Amenity Type not found"))
        pms_api_check_access(user=self.env.user, records=amenity_type)
        return PmsAmenityTypeInfo(
            id=amenity_type.id,
            name=amenity_type.name,
        )
