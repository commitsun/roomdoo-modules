from typing import Annotated

from fastapi import Depends

from odoo import _, api, models
from odoo.exceptions import MissingError

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv

from ..dependencies import legacy_input
from ..pms_api_rest_utils import pms_api_check_access
from ..router import legacy_route
from ..schemas.pms_board_service import PmsBoardServiceInfo, PmsBoardServiceSearchParam
from ..schemas.pms_board_service_line import PmsBoardServiceLineInfo
from ..schemas.pms_search_param import PmsSearchParam

SERVICE = "pms.board.service.service"


@legacy_route("GET", ["/board-services/"], response_model=list[PmsBoardServiceInfo])
async def get_board_services(
    env: AuthenticatedEnv,
    board_services_search_param: Annotated[
        PmsBoardServiceSearchParam, Depends(legacy_input(PmsBoardServiceSearchParam))
    ],
):
    return env[SERVICE].get_board_services(board_services_search_param)


@legacy_route(
    "GET",
    ["/board-services/{board_service_id:int}"],
    response_model=PmsBoardServiceInfo,
)
async def get_board_service(env: AuthenticatedEnv, board_service_id: int):
    return env[SERVICE].get_board_service(board_service_id)


@legacy_route(
    "GET",
    ["/board-services/{board_service_id:int}/lines"],
    response_model=list[PmsBoardServiceLineInfo],
)
async def get_board_service_lines(
    env: AuthenticatedEnv,
    board_service_id: int,
    pms_search_param: Annotated[PmsSearchParam, Depends(legacy_input(PmsSearchParam))],
):
    return env[SERVICE].get_board_service_lines(board_service_id, pms_search_param)


@legacy_route(
    "GET",
    ["/board-services/restricted/{board_service_id:int}"],
    response_model=PmsBoardServiceInfo,
)
async def get_restricted_board_service(env: AuthenticatedEnv, board_service_id: int):
    return env[SERVICE].get_restricted_board_service(board_service_id)


class PmsBoardServiceService(models.AbstractModel):
    _name = "pms.board.service.service"
    _description = "Legacy PMS API service: board-services"

    def _board_service_info(self, board_service, room_type_id=None, default=None):
        return PmsBoardServiceInfo(
            id=board_service.id,
            name=board_service.name,
            roomTypeId=room_type_id,
            amount=round(board_service.list_price, 2),
            boardServiceId=board_service.id,
            productIds=board_service.product_variant_ids.ids,
            boardServiceLineIds=board_service.product_variant_ids.ids,
            isDefaultBoardService=board_service == default,
            pricelistIds=self.env["product.pricelist"]
            .sudo()
            .search([("board_service_ids", "in", board_service.id)])
            .ids,
        )

    def _get_board_service(self, board_service_id):
        board_service = (
            self.env["product.template"]
            .sudo()
            .search([("id", "=", board_service_id), ("is_board_service", "=", True)])
        )
        if not board_service:
            raise MissingError(_("Board Service not found"))
        pms_api_check_access(user=self.env.user, records=board_service)
        return board_service

    @api.private
    def get_board_services(self, board_services_search_param):
        external_app = self.env.user.pms_api_client
        room_only = self.env["product.template"]._room_only_board_service()
        domain = [("is_board_service", "=", True), ("id", "!=", room_only.id)]
        if board_services_search_param.name:
            domain.append(("name", "like", board_services_search_param.name))
        pms_property = self.env["pms.property"]
        if board_services_search_param.pmsPropertyId:
            pms_property = pms_property.sudo().browse(
                board_services_search_param.pmsPropertyId
            )
            domain.extend(
                [
                    "|",
                    ("pms_property_ids", "=", False),
                    ("pms_property_ids", "in", pms_property.id),
                ]
            )

        board_services = self.env["product.template"].sudo().search(domain)
        pms_api_check_access(user=self.env.user, records=board_services)
        # Board services are no longer bound to room types: they are listed
        # once for each room type asked for, or for each one of the property
        room_type_ids = (
            [board_services_search_param.roomTypeId]
            if board_services_search_param.roomTypeId
            else self.env["pms.room"]
            .sudo()
            .search([("pms_property_id", "=", pms_property.id)])
            .mapped("room_type_id.id")
        )
        default = pms_property.default_pricelist_id.default_board_service_id
        result_board_services = [
            self._board_service_info(board_service, room_type_id, default)
            for room_type_id in room_type_ids
            for board_service in board_services
        ]
        if external_app:
            pms_api_check_access(
                user=self.env.user,
                records=self.env["pms.room.type"].sudo().browse(room_type_ids),
            )
            for room_type_id in room_type_ids:
                result_board_services.append(
                    PmsBoardServiceInfo(
                        id=0,
                        name="Solo Alojamiento",
                        roomTypeId=room_type_id,
                        amount=0,
                        boardServiceId=0,
                        boardServiceLineIds=[],
                    )
                )
        return result_board_services

    @api.private
    def get_board_service(self, board_service_id):
        return self._board_service_info(self._get_board_service(board_service_id))

    @api.private
    def get_board_service_lines(self, board_service_id, pms_search_param):
        # The app asks for the lines of board service 0 when the room is
        # booked without board ("room only"): it has none, as before board
        # services became products
        if not board_service_id:
            return []
        board_service = self._get_board_service(board_service_id)
        if (
            pms_search_param.pmsPropertyId
            and board_service.pms_property_ids
            and pms_search_param.pmsPropertyId not in board_service.pms_property_ids.ids
        ):
            return []
        return [
            PmsBoardServiceLineInfo(
                id=product.id,
                name=board_service.name,
                boardServiceId=board_service.id,
                productId=product.id,
                amount=round(product.lst_price, 2),
                isAdults=product.board_guest_type in ("adults", "all"),
                isChildren=product.board_guest_type in ("children", "all"),
            )
            for product in board_service.product_variant_ids
        ]

    @api.private
    def get_restricted_board_service(self, board_service_id):
        board_service = (
            self.env["product.template"]
            .sudo()
            .search([("id", "=", board_service_id), ("is_board_service", "=", True)])
        )
        if not board_service:
            raise MissingError(_("Board Service not found"))
        return PmsBoardServiceInfo(
            id=board_service.id,
            name=board_service.name,
            amount=round(board_service.list_price),
            productIds=board_service.product_variant_ids.ids,
        )
