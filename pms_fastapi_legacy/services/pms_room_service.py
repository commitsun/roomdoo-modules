from datetime import datetime
from typing import Annotated

from fastapi import Depends

from odoo import _, api, models
from odoo.exceptions import MissingError

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv

from ..dependencies import legacy_input
from ..pms_api_rest_utils import pms_api_check_access
from ..router import legacy_route
from ..schemas.pms_room import PmsRoomInfo, PmsRoomSearchParam

SERVICE = "pms.room.service"


@legacy_route("GET", ["/rooms/"], response_model=list[PmsRoomInfo])
async def get_rooms(
    env: AuthenticatedEnv,
    room_search_param: Annotated[
        PmsRoomSearchParam, Depends(legacy_input(PmsRoomSearchParam))
    ],
):
    return env[SERVICE].get_rooms(room_search_param)


@legacy_route("GET", ["/rooms/{room_id:int}"], response_model=PmsRoomInfo)
async def get_room(env: AuthenticatedEnv, room_id: int):
    return env[SERVICE].get_room(room_id)


@legacy_route("PATCH", ["/rooms/p/{room_id:int}"])
async def update_room(
    env: AuthenticatedEnv,
    room_id: int,
    pms_room_info_data: Annotated[PmsRoomInfo, Depends(legacy_input(PmsRoomInfo))],
):
    return env[SERVICE].update_room(room_id, pms_room_info_data)


@legacy_route("DELETE", ["/rooms/{room_id:int}"])
async def delete_room(env: AuthenticatedEnv, room_id: int):
    return env[SERVICE].delete_room(room_id)


@legacy_route("POST", ["/rooms/"])
async def create_room(
    env: AuthenticatedEnv,
    pms_room_info_param: Annotated[PmsRoomInfo, Depends(legacy_input(PmsRoomInfo))],
):
    return env[SERVICE].create_room(pms_room_info_param)


class PmsRoomService(models.AbstractModel):
    _name = "pms.room.service"
    _description = "Legacy PMS API service: rooms"

    @api.private
    def get_rooms(self, room_search_param):
        domain = []
        if room_search_param.name:
            domain.append(("name", "like", room_search_param.name))
        if room_search_param.pmsPropertyId:
            domain.append(("pms_property_id", "=", room_search_param.pmsPropertyId))
        if (
            room_search_param.availabilityFrom
            and room_search_param.availabilityTo
            and room_search_param.pmsPropertyId
        ):
            date_from = datetime.strptime(
                room_search_param.availabilityFrom, "%Y-%m-%d"
            ).date()
            date_to = datetime.strptime(
                room_search_param.availabilityTo, "%Y-%m-%d"
            ).date()
            pms_property = (
                self.env["pms.property"].sudo().browse(room_search_param.pmsPropertyId)
            )
            pms_api_check_access(user=self.env.user, records=pms_property)
            if room_search_param.pricelistId:
                apply_availability_rules = (
                    self.env["pms.availability"]
                    .sudo()
                    .apply_internal_availability_rules()
                )
                pms_property = pms_property.with_context(
                    checkin=date_from,
                    checkout=date_to,
                    room_type_id=False,  # Allows to choose any available room
                    current_lines=room_search_param.currentLines,
                    pricelist_id=room_search_param.pricelistId,
                    real_avail=False if apply_availability_rules else True,
                )
            else:
                pms_property = pms_property.with_context(
                    checkin=date_from,
                    checkout=date_to,
                    room_type_id=False,  # Allows to choose any available room
                    current_lines=room_search_param.currentLines,
                    real_avail=True,
                )
            domain.append(("id", "in", pms_property.free_room_ids.ids))
        result_rooms = []
        rooms = self.env["pms.room"].sudo().search(domain).sorted("sequence")
        pms_api_check_access(user=self.env.user, records=rooms)
        for room in rooms:
            # TODO: avoid, change short_name,
            # set code amenities like a tag in room calendar name?
            short_name = room.short_name
            # if room.room_amenity_ids:
            #     for amenity in room.room_amenity_ids:
            #         if amenity.is_add_code_room_name:
            #             short_name += "%s" % amenity.default_code
            result_rooms.append(
                PmsRoomInfo(
                    id=room.id,
                    name=room.display_name,
                    roomTypeId=room.room_type_id,
                    capacity=room.capacity,
                    childrenCapacity=room.children_capacity,
                    shortName=short_name,
                    roomTypeClassId=room.room_type_id.class_id,
                    ubicationId=room.ubication_id,
                    extraBedsAllowed=room.extra_beds_allowed,
                    roomAmenityIds=room.room_amenity_ids.ids
                    if room.room_amenity_ids
                    else None,
                    roomAmenityInName=room.room_amenity_ids.filtered(
                        lambda x: x.is_add_code_room_name
                    ).default_code
                    if room.room_amenity_ids.filtered(
                        lambda x: x.is_add_code_room_name
                    ).name
                    else "",
                    cleaningStatus=room.cleaning_status,
                )
            )
        return result_rooms

    @api.private
    def get_room(self, room_id):
        room = self.env["pms.room"].sudo().browse(room_id)
        if not room.exists():
            raise MissingError(_("Room not found"))
        pms_api_check_access(user=self.env.user, records=room)
        return PmsRoomInfo(
            id=room.id,
            name=room.name,
            roomTypeId=room.room_type_id,
            capacity=room.capacity,
            childrenCapacity=room.children_capacity,
            shortName=room.short_name,
            extraBedsAllowed=room.extra_beds_allowed,
            cleaningStatus=room.cleaning_status,
        )

    @api.private
    def update_room(self, room_id, pms_room_info_data):
        room = self.env["pms.room"].sudo().browse(room_id)
        if not room.exists():
            raise MissingError(_("Room not found"))
        pms_api_check_access(user=self.env.user, records=room)
        room_vals = {}
        if pms_room_info_data.name:
            room_vals["name"] = pms_room_info_data.name
        if (
            pms_room_info_data.cleaningStatus
            and pms_room_info_data.cleaningStatus != room.cleaning_status
        ):
            room_vals["cleaning_status"] = pms_room_info_data.cleaningStatus
        if room_vals:
            room.write(room_vals)

    @api.private
    def delete_room(self, room_id):
        room = self.env["pms.room"].sudo().browse(room_id)
        if not room.exists():
            raise MissingError(_("Room not found"))
        pms_api_check_access(user=self.env.user, records=room)
        room.active = False

    @api.private
    def create_room(self, pms_room_info_param):
        pms_property = (
            self.env["pms.property"].sudo().browse(pms_room_info_param.pmsPropertyId)
        )
        if not pms_property.exists():
            raise MissingError(_("Property not found"))
        pms_api_check_access(user=self.env.user, records=pms_property)
        room = (
            self.env["pms.room"]
            .sudo()
            .create(
                {
                    "name": pms_room_info_param.name,
                    "room_type_id": pms_room_info_param.roomTypeId,
                    "capacity": pms_room_info_param.capacity,
                    "children_capacity": pms_room_info_param.childrenCapacity or 0,
                    "short_name": pms_room_info_param.shortName,
                    "pms_property_id": pms_room_info_param.pmsPropertyId,
                }
            )
        )
        return room.id
