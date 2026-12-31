from datetime import datetime, timedelta
from typing import Annotated

from fastapi import Depends

from odoo import _, api, fields, models
from odoo.exceptions import MissingError

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv

from ..dependencies import legacy_input
from ..pms_api_rest_utils import pms_api_check_access
from ..router import legacy_route
from ..schemas.pms_avail import PmsAvailInfo, PmsAvailInfoRoomType, PmsAvailSearchParam

SERVICE = "pms.avail.service"


@legacy_route("GET", ["/avails/"], response_model=list[PmsAvailInfo])
async def get_avails(
    env: AuthenticatedEnv,
    avails_search_param: Annotated[
        PmsAvailSearchParam, Depends(legacy_input(PmsAvailSearchParam))
    ],
):
    return env[SERVICE].get_avails(avails_search_param)


@legacy_route(
    "GET", ["/avails/count-avail-rooms"], response_model=list[PmsAvailInfoRoomType]
)
async def get_count_avail_rooms(
    env: AuthenticatedEnv,
    avails_search_param: Annotated[
        PmsAvailSearchParam, Depends(legacy_input(PmsAvailSearchParam))
    ],
):
    return env[SERVICE].get_count_avail_rooms(avails_search_param)


class PmsAvailService(models.AbstractModel):
    _name = "pms.avail.service"
    _description = "Legacy PMS API service: avails"

    @api.private
    def get_avails(self, avails_search_param):
        if not (
            avails_search_param.availabilityFrom
            and avails_search_param.availabilityTo
            and avails_search_param.pmsPropertyId
        ):
            raise MissingError(_("Missing required parameters"))
        pricelist_id = avails_search_param.pricelistId or False
        room_type_id = avails_search_param.roomTypeId or False
        pms_property = (
            self.env["pms.property"].sudo().browse(avails_search_param.pmsPropertyId)
        )
        pms_api_check_access(user=self.env.user, records=pms_property)
        result_avails = []
        date_from = fields.Date.from_string(avails_search_param.availabilityFrom)
        date_to = fields.Date.from_string(avails_search_param.availabilityTo)
        dates = [
            date_from + timedelta(days=x)
            for x in range(0, (date_to - date_from).days + 1)
        ]
        for item_date in dates:
            pms_property = pms_property.with_context(
                checkin=item_date,
                checkout=item_date + timedelta(days=1),
                room_type_id=room_type_id,
                current_lines=avails_search_param.currentLines or False,
                pricelist_id=pricelist_id,
                real_avail=True,
            )
            result_avails.append(
                PmsAvailInfo(
                    date=datetime.combine(item_date, datetime.min.time()).isoformat(),
                    roomIds=pms_property.free_room_ids.ids,
                )
            )
        return result_avails

    @api.private
    def get_count_avail_rooms(self, avails_search_param):
        domain = []
        room_type_dict = {}
        if avails_search_param.pmsPropertyId:
            domain.append(("pms_property_id", "=", avails_search_param.pmsPropertyId))
        if (
            avails_search_param.availabilityFrom
            and avails_search_param.availabilityTo
            and avails_search_param.pmsPropertyId
        ):
            date_from = datetime.strptime(
                avails_search_param.availabilityFrom, "%Y-%m-%d"
            ).date()
            date_to = datetime.strptime(
                avails_search_param.availabilityTo, "%Y-%m-%d"
            ).date()
            pms_property = (
                self.env["pms.property"]
                .sudo()
                .browse(avails_search_param.pmsPropertyId)
            )
            pms_api_check_access(user=self.env.user, records=pms_property)
            room_types = pms_property.room_ids.mapped("room_type_id")
            for room_type in room_types:
                if avails_search_param.pricelistId:
                    apply_availability_rules = (
                        self.env["pms.availability"]
                        .sudo()
                        .apply_internal_availability_rules()
                    )
                    pms_property = pms_property.with_context(
                        checkin=date_from,
                        checkout=date_to,
                        room_type_id=room_type.id,
                        pricelist_id=avails_search_param.pricelistId,
                        real_avail=False if apply_availability_rules else True,
                    )
                else:
                    pms_property = pms_property.with_context(
                        checkin=date_from,
                        checkout=date_to,
                        room_type_id=room_type.id,
                        real_avail=True,
                    )
                room_type_dict[room_type.id] = pms_property.availability

        result_rooms = []
        for room_type_id, count in room_type_dict.items():
            result_rooms.append(
                PmsAvailInfoRoomType(
                    roomTypeId=room_type_id,
                    count=count,
                )
            )
        return result_rooms
