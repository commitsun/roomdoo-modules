from datetime import datetime
from typing import Annotated

from fastapi import Depends

from odoo import _, api, models
from odoo.exceptions import MissingError

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv

from ..dependencies import legacy_input
from ..pms_api_rest_utils import pms_api_check_access
from ..router import legacy_route
from ..schemas.pms_reservation_line import (
    PmsReservationLineInfo,
    PmsReservationLineSearchParam,
)

SERVICE = "pms.reservation.line.service"


@legacy_route(
    "GET",
    ["/reservation-lines/{reservation_line_id:int}"],
    response_model=PmsReservationLineInfo,
)
async def get_reservation_line(env: AuthenticatedEnv, reservation_line_id: int):
    return env[SERVICE].get_reservation_line(reservation_line_id)


@legacy_route(
    "GET", ["/reservation-lines/"], response_model=list[PmsReservationLineInfo]
)
async def get_reservation_lines(
    env: AuthenticatedEnv,
    pms_reservation_lines_search_param: Annotated[
        PmsReservationLineSearchParam,
        Depends(legacy_input(PmsReservationLineSearchParam)),
    ],
):
    return env[SERVICE].get_reservation_lines(pms_reservation_lines_search_param)


@legacy_route("PATCH", ["/reservation-lines/p/{reservation_line_id:int}"])
async def update_reservation_line(
    env: AuthenticatedEnv,
    reservation_line_id: int,
    reservation_line_info: Annotated[
        PmsReservationLineInfo, Depends(legacy_input(PmsReservationLineInfo))
    ],
):
    return env[SERVICE].update_reservation_line(
        reservation_line_id, reservation_line_info
    )


class PmsReservationLineService(models.AbstractModel):
    _name = "pms.reservation.line.service"
    _description = "Legacy PMS API service: reservation-lines"

    @api.private
    def get_reservation_line(self, reservation_line_id):
        reservation_line = (
            self.env["pms.reservation.line"]
            .sudo()
            .search([("id", "=", reservation_line_id)])
        )
        pms_api_check_access(user=self.env.user, records=reservation_line)
        if reservation_line:
            return PmsReservationLineInfo(
                id=reservation_line.id,
                date=datetime.combine(
                    reservation_line.date, datetime.min.time()
                ).isoformat(),
                price=round(reservation_line.price, 2),
                discount=round(reservation_line.discount, 2),
                cancelDiscount=round(reservation_line.cancel_discount, 2),
                roomId=reservation_line.room_id.id,
                reservationId=reservation_line.reservation_id.id,
                pmsPropertyId=reservation_line.pms_property_id.id,
                isReselling=reservation_line.is_reselling,
            )
        else:
            raise MissingError(_("Reservation Line not found"))

    @api.private
    def get_reservation_lines(self, pms_reservation_lines_search_param):
        result = []
        if (
            pms_reservation_lines_search_param.dateFrom
            and pms_reservation_lines_search_param.dateTo
            and pms_reservation_lines_search_param.pmsPropertyId
        ):
            date_from = datetime.strptime(
                pms_reservation_lines_search_param.dateFrom, "%Y-%m-%d"
            ).date()
            date_to = datetime.strptime(
                pms_reservation_lines_search_param.dateTo, "%Y-%m-%d"
            ).date()

            domain = [
                ("date", ">=", date_from),
                ("date", "<", date_to),
                (
                    "pms_property_id",
                    "=",
                    pms_reservation_lines_search_param.pmsPropertyId,
                ),
            ]
            reservation_lines = self.env["pms.reservation.line"].sudo().search(domain)
            pms_api_check_access(user=self.env.user, records=reservation_lines)
            for reservation_line in reservation_lines:
                result.append(
                    PmsReservationLineInfo(
                        id=reservation_line.id,
                        date=datetime.combine(
                            reservation_line.date, datetime.min.time()
                        ).isoformat(),
                        price=round(reservation_line.price, 2),
                        discount=round(reservation_line.discount, 2),
                        cancelDiscount=round(reservation_line.cancel_discount, 2),
                        roomId=reservation_line.room_id.id,
                        reservationId=reservation_line.reservation_id.id,
                        pmsPropertyId=reservation_line.pms_property_id.id,
                        isReselling=reservation_line.is_reselling,
                        reservationType=reservation_line.reservation_id.reservation_type,
                        state=reservation_line.state,
                        isSplitted=reservation_line.reservation_id.splitted,
                    )
                )
        return result

    @api.private
    def update_reservation_line(self, reservation_line_id, reservation_line_info):
        reservation_line = (
            self.env["pms.reservation.line"]
            .sudo()
            .search([("id", "=", reservation_line_id)])
        )
        vals = dict()
        if reservation_line:
            pms_api_check_access(user=self.env.user, records=reservation_line)
            if reservation_line_info.price is not None:
                vals["price"] = reservation_line_info.price
            if reservation_line_info.discount is not None:
                vals["discount"] = reservation_line_info.discount
            if reservation_line_info.cancelDiscount is not None:
                vals["cancel_discount"] = reservation_line_info.cancelDiscount
            if reservation_line_info.roomId:
                vals["room_id"] = reservation_line_info.roomId
            if reservation_line_info.isReselling is not None:
                vals["is_reselling"] = reservation_line_info.isReselling
            reservation_line.write(vals)
        else:
            raise MissingError(_("Reservation Line not found"))
