from typing import Annotated

from fastapi import Depends

from odoo import api, models

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv

from ..dependencies import legacy_input
from ..pms_api_rest_utils import pms_api_check_access, url_image_pms_api_rest
from ..router import legacy_route
from ..schemas.pms_room_type_class import (
    PmsRoomTypeClassInfo,
    PmsRoomTypeClassSearchParam,
)

SERVICE = "pms.room.type.class.service"


@legacy_route("GET", ["/room-type-classes/"], response_model=list[PmsRoomTypeClassInfo])
async def get_room_type_class(
    env: AuthenticatedEnv,
    room_type_class_search_param: Annotated[
        PmsRoomTypeClassSearchParam, Depends(legacy_input(PmsRoomTypeClassSearchParam))
    ],
):
    return env[SERVICE].get_room_type_class(room_type_class_search_param)


class PmsRoomTypeClassService(models.AbstractModel):
    _name = "pms.room.type.class.service"
    _description = "Legacy PMS API service: room-type-classes"

    @api.private
    def get_room_type_class(self, room_type_class_search_param):
        if room_type_class_search_param.pmsPropertyIds:
            room_type_classes = (
                self.env["pms.room"]
                .sudo()
                .search(
                    [
                        (
                            "pms_property_id",
                            "in",
                            room_type_class_search_param.pmsPropertyIds,
                        )
                    ]
                )
                .mapped("room_type_id")
                .mapped("class_id")
            )
        else:
            room_type_classes = (
                self.env["pms.room.type.class"]
                .sudo()
                .search([("pms_property_ids", "=", False)])
            )
        pms_api_check_access(user=self.env.user, records=room_type_classes)
        result_room_type_class = []
        for room in room_type_classes:
            result_room_type_class.append(
                PmsRoomTypeClassInfo(
                    id=room.id,
                    name=room.name,
                    defaultCode=room.default_code if room.default_code else None,
                    pmsPropertyIds=room.pms_property_ids.mapped("id"),
                    imageUrl=url_image_pms_api_rest(
                        "pms.room.type.class", room.id, "icon_pms_api_rest"
                    ),
                )
            )
        return result_room_type_class
