from typing import Annotated

from fastapi import Depends

from odoo import _, api, models
from odoo.exceptions import MissingError

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv

from ..dependencies import legacy_input
from ..pms_api_rest_utils import pms_api_check_access
from ..router import legacy_route
from ..schemas.pms_board_service_line import (
    PmsBoardServiceLineInfo,
    PmsBoardServiceLineSearchParam,
)

SERVICE = "pms.board.service.line.service"


@legacy_route(
    "GET", ["/board-service-lines/"], response_model=list[PmsBoardServiceLineInfo]
)
async def get_board_service_lines(
    env: AuthenticatedEnv,
    board_service_lines_search_param: Annotated[
        PmsBoardServiceLineSearchParam,
        Depends(legacy_input(PmsBoardServiceLineSearchParam)),
    ],
):
    return env[SERVICE].get_board_service_lines(board_service_lines_search_param)


@legacy_route(
    "GET",
    ["/board-service-lines/{board_service_line_id:int}"],
    response_model=PmsBoardServiceLineInfo,
)
async def get_board_service_line(env: AuthenticatedEnv, board_service_line_id: int):
    return env[SERVICE].get_board_service_line(board_service_line_id)


class PmsBoardServiceService(models.AbstractModel):
    _name = "pms.board.service.line.service"
    _description = "Legacy PMS API service: board-service-lines"

    # The lines of a board service are its variants: one for each kind of
    # guest, or a single one for every guest

    def _board_service_line_info(self, product):
        return PmsBoardServiceLineInfo(
            id=product.id,
            name=product.product_tmpl_id.name,
            boardServiceId=product.product_tmpl_id.id,
            productId=product.id,
            amount=round(product.lst_price, 2),
        )

    @api.private
    def get_board_service_lines(self, board_service_lines_search_param):
        room_only = self.env["product.template"]._room_only_board_service()
        domain = [
            ("is_board_service", "=", True),
            ("product_tmpl_id", "!=", room_only.id),
        ]
        if board_service_lines_search_param.boardServiceId:
            domain.append(
                (
                    "product_tmpl_id",
                    "=",
                    board_service_lines_search_param.boardServiceId,
                )
            )
        products = self.env["product.product"].sudo().search(domain)
        pms_api_check_access(user=self.env.user, records=products.product_tmpl_id)
        return [self._board_service_line_info(product) for product in products]

    @api.private
    def get_board_service_line(self, board_service_line_id):
        product = (
            self.env["product.product"]
            .sudo()
            .search(
                [("id", "=", board_service_line_id), ("is_board_service", "=", True)]
            )
        )
        if not product:
            raise MissingError(_("Board service line not found"))
        pms_api_check_access(user=self.env.user, records=product.product_tmpl_id)
        return self._board_service_line_info(product)
