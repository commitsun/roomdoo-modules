from typing import Annotated

from fastapi import Depends

from odoo import _, api, models
from odoo.exceptions import MissingError

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv

from ..dependencies import legacy_input
from ..pms_api_rest_utils import pms_api_check_access
from ..router import legacy_route
from ..schemas.pms_room_type import PmsRoomTypeInfo, PmsRoomTypeSearchParam

SERVICE = "pms.room.type.service"


@legacy_route("GET", ["/room-types/"], response_model=list[PmsRoomTypeInfo])
async def get_room_types(
    env: AuthenticatedEnv,
    room_type_search_param: Annotated[
        PmsRoomTypeSearchParam, Depends(legacy_input(PmsRoomTypeSearchParam))
    ],
):
    return env[SERVICE].get_room_types(room_type_search_param)


@legacy_route(
    "GET", ["/room-types/restricted/{room_type_id:int}"], response_model=PmsRoomTypeInfo
)
async def get_restricted_room_type(env: AuthenticatedEnv, room_type_id: int):
    return env[SERVICE].get_restricted_room_type(room_type_id)


class PmsRoomTypeService(models.AbstractModel):
    _name = "pms.room.type.service"
    _description = "Legacy PMS API service: room-types"

    @api.private
    def get_room_types(self, room_type_search_param):
        room_type_all_properties = (
            self.env["pms.room.type"].sudo().search([("pms_property_ids", "=", False)])
        )
        if room_type_search_param.pmsPropertyIds:
            room_types = set()
            for index, prop in enumerate(room_type_search_param.pmsPropertyIds):
                room_types_with_query_property = (
                    self.env["pms.room.type"]
                    .sudo()
                    .search([("pms_property_ids", "=", prop)])
                )
                if index == 0:
                    room_types = set(room_types_with_query_property.ids)
                else:
                    room_types = room_types.intersection(
                        set(room_types_with_query_property.ids)
                    )
            room_types_total = list(
                set(list(room_types) + room_type_all_properties.ids)
            )
        else:
            room_types_total = list(room_type_all_properties.ids)
        domain = [
            ("id", "in", room_types_total),
        ]

        result_rooms = []
        room_types = self.env["pms.room.type"].sudo().search(domain)
        pms_api_check_access(user=self.env.user, records=room_types)
        for room in room_types:
            result_rooms.append(
                PmsRoomTypeInfo(
                    id=room.id,
                    name=room.name,
                    pmsPropertyIds=room.pms_property_ids.mapped("id"),
                    defaultCode=room.default_code,
                    price=round(room.list_price, 2),
                    minPrice=room.min_price,
                    classId=room.class_id,
                    defaultMaxAvail=room.default_max_avail,
                    defaultQuota=room.default_quota,
                    maxOccupancy=room.max_occupancy,
                    defaultOccupancy=room.default_occupancy,
                    **self._get_price_derivation_info(room),
                )
            )
        return result_rooms

    @api.private
    def get_restricted_room_type(self, room_type_id):
        room_type_record = self.env["pms.room.type"].sudo().browse(room_type_id)
        if room_type_record.exists():
            return PmsRoomTypeInfo(
                id=room_type_record.id,
                name=room_type_record.name,
                pmsPropertyIds=room_type_record.pms_property_ids.mapped("id"),
                defaultCode=room_type_record.default_code,
                price=round(room_type_record.list_price, 2),
                minPrice=room_type_record.min_price,
                classId=room_type_record.class_id,
                defaultMaxAvail=room_type_record.default_max_avail,
                defaultQuota=room_type_record.default_quota,
                maxOccupancy=room_type_record.max_occupancy,
                defaultOccupancy=room_type_record.default_occupancy,
                **self._get_price_derivation_info(room_type_record),
            )
        else:
            raise MissingError(_("Room Type Class not found"))

    def _get_price_derivation_info(self, room_type):
        """The room type the price is derived from, its variation and where.

        Values of the room type info. The variation (type and value) applies
        in the pricelists the price is derived in (all of them when the list
        is empty), on the days they have no rule of their own for the room
        type. They are all None when the price is not derived.
        """
        # Read as stored, as pms does: neither the access of the user to the
        # pricelists nor archiving them may empty the list, which would read
        # as deriving the price in all the pricelists
        stored = room_type.sudo().with_context(active_test=False)
        if not stored.price_base_room_type_id:
            return {
                "priceBaseRoomTypeId": None,
                "priceDerivationType": None,
                "priceDerivationValue": None,
                "priceDerivationPricelistIds": None,
            }
        return {
            "priceBaseRoomTypeId": stored.price_base_room_type_id.id,
            "priceDerivationType": stored.price_derivation_type,
            "priceDerivationValue": stored.price_derivation_value,
            "priceDerivationPricelistIds": sorted(
                stored.price_derivation_pricelist_ids.ids
            ),
        }
