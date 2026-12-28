from typing import Annotated

from fastapi import Depends

from odoo import _, api, models
from odoo.exceptions import MissingError

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv

from ..dependencies import legacy_input
from ..pms_api_rest_utils import pms_api_check_access
from ..router import legacy_route
from ..schemas.pms_amenity import PmsAmenityInfo, PmsAmenitySearchParam

SERVICE = "pms.amenity.service"


@legacy_route("GET", ["/amenities/"], response_model=list[PmsAmenityInfo])
async def get_amenities(
    env: AuthenticatedEnv,
    amenities_search_param: Annotated[
        PmsAmenitySearchParam, Depends(legacy_input(PmsAmenitySearchParam))
    ],
):
    return env[SERVICE].get_amenities(amenities_search_param)


@legacy_route("GET", ["/amenities/{amenity_id:int}"], response_model=PmsAmenityInfo)
async def get_amenity(env: AuthenticatedEnv, amenity_id: int):
    return env[SERVICE].get_amenity(amenity_id)


class PmsAmenityService(models.AbstractModel):
    _name = "pms.amenity.service"
    _description = "Legacy PMS API service: amenities"

    @api.private
    def get_amenities(self, amenities_search_param):
        domain = [("pms_amenity_type_id", "!=", False)]
        if amenities_search_param.name:
            domain.append(("name", "like", amenities_search_param.name))
        if amenities_search_param.pmsPropertyId:
            domain.extend(
                [
                    "|",
                    ("pms_property_ids", "in", amenities_search_param.pmsPropertyId),
                    ("pms_property_ids", "=", False),
                ]
            )
        result_amenities = []
        amenities = self.env["pms.amenity"].sudo().search(domain)
        pms_api_check_access(user=self.env.user, records=amenities)
        for amenity in amenities:
            result_amenities.append(
                PmsAmenityInfo(
                    id=amenity.id,
                    name=amenity.name,
                    amenityTypeId=amenity.pms_amenity_type_id.id,
                    addInRoomName=amenity.is_add_code_room_name,
                    defaultCode=amenity.default_code if amenity.default_code else None,
                )
            )
        return result_amenities

    @api.private
    def get_amenity(self, amenity_id):
        amenity = self.env["pms.amenity"].sudo().search([("id", "=", amenity_id)])
        if amenity:
            pms_api_check_access(user=self.env.user, records=amenity)
            return PmsAmenityInfo(
                id=amenity.id,
                name=amenity.name,
                defaultCode=amenity.default_code if amenity.default_code else None,
                amenityTypeId=amenity.pms_amenity_type_id.id
                if amenity.pms_amenity_type_id
                else None,
            )
        else:
            raise MissingError(_("Amenity not found"))
