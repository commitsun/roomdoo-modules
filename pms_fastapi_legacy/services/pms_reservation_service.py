import base64
import os
import re
import tempfile
from datetime import datetime, timedelta
from typing import Annotated

import pytz
import werkzeug.exceptions
from fastapi import Depends

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import AccessError, MissingError
from odoo.fields import Domain
from odoo.tools.safe_eval import safe_eval

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv, PublicEnv
from odoo.addons.portal.controllers.portal import CustomerPortal

from ..dependencies import legacy_input
from ..pms_api_rest_utils import (
    pms_api_check_access,
    precheckin_share_url,
    url_image_pms_api_rest,
)
from ..router import legacy_route
from ..schemas.pms_checkin_partner import (
    PmsCheckinPartnerInfo,
    PmsCheckinPartnerInfoOutput,
)
from ..schemas.pms_folio import PmsFolioPublicInfo
from ..schemas.pms_partner import PmsPartnerInfo, PmsPartnerSearchParam
from ..schemas.pms_report import PmsReportSearchParam, PmsTransactionReportOutput
from ..schemas.pms_reservation import (
    PmsReservationInfo,
    PmsReservationPublicInfo,
    PmsReservationSearchParam,
    PmsReservationShortInfo,
)
from ..schemas.pms_reservation_line import PmsReservationLineInfo
from ..schemas.pms_search_param import PmsSearchParam
from ..schemas.pms_service import PmsServiceInfo
from ..schemas.pms_service_line import PmsServiceLineInfo
from ..schemas.pms_wizard_state import PmsWizardStateInfo

SERVICE = "pms.reservation.service"


@legacy_route(
    "GET", ["/reservations/{reservation_id:int}"], response_model=PmsReservationInfo
)
async def get_reservation(
    env: AuthenticatedEnv,
    reservation_id: int,
    pms_search_param: Annotated[PmsSearchParam, Depends(legacy_input(PmsSearchParam))],
):
    return env[SERVICE].get_reservation(reservation_id, pms_search_param)


@legacy_route("PATCH", ["/reservations/p/{reservation_id:int}"])
async def update_reservation(
    env: AuthenticatedEnv,
    reservation_id: int,
    reservation_data: Annotated[
        PmsReservationInfo, Depends(legacy_input(PmsReservationInfo))
    ],
):
    return env[SERVICE].update_reservation(reservation_id, reservation_data)


@legacy_route(
    "GET",
    ["/reservations/{reservation_id:int}/reservation-lines"],
    response_model=list[PmsReservationLineInfo],
)
async def get_reservation_line(env: AuthenticatedEnv, reservation_id: int):
    return env[SERVICE].get_reservation_line(reservation_id)


@legacy_route("POST", ["/reservations/{reservation_id:int}/reservation-lines"])
async def create_reservation_line(
    env: AuthenticatedEnv,
    reservation_id: int,
    reservation_line_info: Annotated[
        PmsReservationLineInfo, Depends(legacy_input(PmsReservationLineInfo))
    ],
):
    return env[SERVICE].create_reservation_line(reservation_id, reservation_line_info)


@legacy_route(
    "DELETE",
    ["/reservations/{reservation_id:int}/reservation-lines/{reservation_line_id:int}"],
)
async def delete_reservation_line(
    env: AuthenticatedEnv, reservation_id: int, reservation_line_id: int
):
    return env[SERVICE].delete_reservation_line(reservation_id, reservation_line_id)


@legacy_route(
    "PATCH",
    [
        "/reservations/p/{_reservation_id:int}/reservation-lines/{reservation_line_id:int}"
    ],
)
async def update_reservation_lines(
    env: AuthenticatedEnv,
    _reservation_id: int,
    reservation_line_id: int,
    reservation_line_param: Annotated[
        PmsReservationLineInfo, Depends(legacy_input(PmsReservationLineInfo))
    ],
):
    return env[SERVICE].update_reservation_lines(
        _reservation_id, reservation_line_id, reservation_line_param
    )


@legacy_route(
    "GET",
    ["/reservations/{reservation_id:int}/services"],
    response_model=list[PmsServiceInfo],
)
async def get_reservation_services(env: AuthenticatedEnv, reservation_id: int):
    return env[SERVICE].get_reservation_services(reservation_id)


@legacy_route("POST", ["/reservations/{reservation_id:int}/services"])
async def create_reservation_service(
    env: AuthenticatedEnv,
    reservation_id: int,
    service_info: Annotated[PmsServiceInfo, Depends(legacy_input(PmsServiceInfo))],
):
    return env[SERVICE].create_reservation_service(reservation_id, service_info)


@legacy_route(
    "GET",
    ["/reservations/{reservation_id:int}/checkin-partners"],
    response_model=list[PmsCheckinPartnerInfoOutput],
)
async def get_checkin_partners(env: AuthenticatedEnv, reservation_id: int):
    return env[SERVICE].get_checkin_partners(reservation_id)


@legacy_route(
    "PATCH",
    ["/reservations/p/{reservation_id:int}/checkin-partners/{checkin_partner_id:int}"],
)
async def write_reservation_checkin_partner(
    env: AuthenticatedEnv,
    reservation_id: int,
    checkin_partner_id: int,
    pms_checkin_partner_info: Annotated[
        PmsCheckinPartnerInfo, Depends(legacy_input(PmsCheckinPartnerInfo))
    ],
):
    return env[SERVICE].write_reservation_checkin_partner(
        reservation_id, checkin_partner_id, pms_checkin_partner_info
    )


@legacy_route("GET", ["/reservations/"], response_model=list[PmsReservationInfo])
async def get_reservations(
    env: AuthenticatedEnv,
    pms_search_param: Annotated[
        PmsReservationSearchParam, Depends(legacy_input(PmsReservationSearchParam))
    ],
):
    return env[SERVICE].get_reservations(pms_search_param)


@legacy_route(
    "GET",
    ["/reservations/partner-as-host"],
    response_model=list[PmsReservationShortInfo],
)
async def get_reservations_for_partners_as_host(
    env: AuthenticatedEnv,
    pms_partner_search_param: Annotated[
        PmsPartnerSearchParam, Depends(legacy_input(PmsPartnerSearchParam))
    ],
):
    return env[SERVICE].get_reservations_for_partners_as_host(pms_partner_search_param)


@legacy_route(
    "GET",
    ["/reservations/partner-as-customer"],
    response_model=list[PmsReservationShortInfo],
)
async def get_reservations_for_partner_as_customer(
    env: AuthenticatedEnv,
    pms_partner_search_param: Annotated[
        PmsPartnerSearchParam, Depends(legacy_input(PmsPartnerSearchParam))
    ],
):
    return env[SERVICE].get_reservations_for_partner_as_customer(
        pms_partner_search_param
    )


@legacy_route("POST", ["/reservations/{reservation_id:int}/checkin-partners"])
async def create_reservation_checkin_partner(
    env: AuthenticatedEnv,
    reservation_id: int,
    pms_checkin_partner_info: Annotated[
        PmsCheckinPartnerInfo, Depends(legacy_input(PmsCheckinPartnerInfo))
    ],
):
    return env[SERVICE].create_reservation_checkin_partner(
        reservation_id, pms_checkin_partner_info
    )


@legacy_route(
    "DELETE",
    ["/reservations/{reservation_id:int}/checkin-partners/{checkin_partner_id:int}"],
)
async def delete_reservation_checkin_partner(
    env: AuthenticatedEnv, reservation_id: int, checkin_partner_id: int
):
    return env[SERVICE].delete_reservation_checkin_partner(
        reservation_id, checkin_partner_id
    )


@legacy_route(
    "GET",
    ["/reservations/{reservation_id:int}/checkin-report"],
    response_model=PmsTransactionReportOutput,
)
async def print_all_checkins(env: AuthenticatedEnv, reservation_id: int):
    return env[SERVICE].print_all_checkins(reservation_id)


@legacy_route(
    "GET",
    [
        "/reservations/{reservation_id:int}/checkin-partners/{checkin_partner_id:int}/checkin-report"
    ],
    response_model=PmsTransactionReportOutput,
)
async def print_checkin(
    env: AuthenticatedEnv, reservation_id: int, checkin_partner_id: int
):
    return env[SERVICE].print_checkin(reservation_id, checkin_partner_id)


@legacy_route(
    "GET", ["/reservations/kelly-report"], response_model=PmsTransactionReportOutput
)
async def kelly_report(
    env: AuthenticatedEnv,
    pms_report_search_param: Annotated[
        PmsReportSearchParam, Depends(legacy_input(PmsReportSearchParam))
    ],
):
    return env[SERVICE].kelly_report(pms_report_search_param)


@legacy_route(
    "GET", ["/reservations/arrivals-report"], response_model=PmsTransactionReportOutput
)
async def arrivals_report(
    env: AuthenticatedEnv,
    pms_report_search_param: Annotated[
        PmsReportSearchParam, Depends(legacy_input(PmsReportSearchParam))
    ],
):
    return env[SERVICE].arrivals_report(pms_report_search_param)


@legacy_route(
    "GET",
    ["/reservations/departures-report"],
    response_model=PmsTransactionReportOutput,
)
async def departures_report(
    env: AuthenticatedEnv,
    pms_report_search_param: Annotated[
        PmsReportSearchParam, Depends(legacy_input(PmsReportSearchParam))
    ],
):
    return env[SERVICE].departures_report(pms_report_search_param)


@legacy_route(
    "GET",
    ["/reservations/{reservation_id:int}/wizard-states"],
    response_model=PmsWizardStateInfo,
)
async def wizard_states(env: AuthenticatedEnv, reservation_id: int):
    return env[SERVICE].wizard_states(reservation_id)


@legacy_route(
    "GET",
    ["/reservations/{reservation_id:int}/precheckin/{token}"],
    response_model=PmsFolioPublicInfo,
)
async def get_reservation_public_info(env: PublicEnv, reservation_id: int, token: str):
    return env[SERVICE].get_reservation_public_info(reservation_id, token)


@legacy_route(
    "GET",
    [
        "/reservations/{reservation_id:int}/precheckin-reservation/{token}/partner/{documentType}/{documentNumber}"
    ],
    response_model=list[PmsPartnerInfo],
)
async def get_checkin_partner_by_doc_number(
    env: PublicEnv,
    reservation_id: int,
    token: str,
    documentType: str,
    documentNumber: str,
):
    return env[SERVICE].get_checkin_partner_by_doc_number(
        reservation_id, token, documentType, documentNumber
    )


@legacy_route(
    "PATCH",
    [
        "/reservations/{reservation_id:int}/precheckin-reservation/{token}/checkin-partners/{checkin_partner_id:int}"
    ],
)
async def patch_checkin_partner(
    env: PublicEnv,
    reservation_id: int,
    token: str,
    checkin_partner_id: int,
    pms_checkin_partner_info: Annotated[
        PmsCheckinPartnerInfo, Depends(legacy_input(PmsCheckinPartnerInfo))
    ],
):
    return env[SERVICE].patch_checkin_partner(
        reservation_id, token, checkin_partner_id, pms_checkin_partner_info
    )


@legacy_route(
    "GET", ["/reservations/{reservation_id:int}/precheckin/{token}/folio-adults"]
)
async def are_there_adults_registered_in_folio(
    env: PublicEnv,
    reservation_id: int,
    token: str,
    checkin_partner_search_params: Annotated[
        PmsCheckinPartnerInfo, Depends(legacy_input(PmsCheckinPartnerInfo))
    ],
):
    return env[SERVICE].are_there_adults_registered_in_folio(
        reservation_id, token, checkin_partner_search_params
    )


def is_adult(birthdate):
    if not birthdate:
        return False
    today = datetime.now()
    age = (
        today.year
        - birthdate.year
        - ((today.month, today.day) < (birthdate.month, birthdate.day))
    )
    return age >= 18


def find_opposite_relationship(relationship_code):
    inverse_relationships = {
        "PM": "HJ",  # Padre o Madre -> Hijo
        "HJ": "PM",  # Hijo -> Padre o Madre
        "TU": "OT",  # Tutor -> Otro (sin inverso claro)
        "TI": "SB",  # Tío -> Sobrino
        "HR": "HR",  # Hermano -> Hermano
        "AB": "NI",  # Abuelo -> Nieto
        "NI": "AB",  # Nieto -> Abuelo
        "BA": "BN",  # Bisabuelo -> Bisnieto
        "BN": "BA",  # Bisnieto -> Bisabuelo
        "CD": "CD",  # Cuñado -> Cuñado
        "CY": "CY",  # Cónyuge -> Cónyuge
        "SB": "TI",  # Sobrino -> Tío
        "SG": "YN",  # Suegro -> Yerno o Nuera
        "YN": "SG",  # Yerno o Nuera -> Suegro
        "OT": "OT",  # Otro -> Otro
    }
    # Buscar la relación inversa
    related_code = inverse_relationships.get(
        relationship_code, "OT"
    )  # Devuelve 'OT' si el código no es válido
    return related_code


def remove_html_tags(text):
    pattern = re.compile(r"<.*?>")
    text_clean = re.sub(pattern, "", text)
    return text_clean


class PmsReservationService(models.AbstractModel):
    _name = "pms.reservation.service"
    _description = "Legacy PMS API service: reservations"

    # ----------------------------------------------------------------------------------
    # HEAD RESERVATION------------------------------------------------------------------
    # ----------------------------------------------------------------------------------

    @api.private
    def get_reservation(self, reservation_id, pms_search_param):
        domain = list()
        domain.append(("id", "=", reservation_id))
        if pms_search_param.pmsPropertyId:
            domain.append(("pms_property_id", "=", pms_search_param.pmsPropertyId))
        reservation = self.env["pms.reservation"].sudo().search(domain)
        if not reservation.exists():
            raise MissingError(_("Reservation not found"))
        pms_api_check_access(user=self.env.user, records=reservation)
        res = []
        if not reservation:
            pass
        else:
            # messages = []
            # import re

            # text = re.compile("<.*?>")
            # for message in reservation.message_ids.sorted(key=lambda x: x.date):
            #     messages.append(
            #         {
            #             "author": message.author_id.name,
            #             "date": str(message.date),
            #   # print(self.env["ir.fields.converter"].text_from_html(message.body))
            #             "body": re.sub(text, "", message.body),
            #         }
            #     )
            property_tz = pytz.timezone(reservation.pms_property_id.tz or "UTC")
            create_date_local = pytz.UTC.localize(reservation.create_date).astimezone(
                property_tz
            )
            res = PmsReservationInfo(
                id=reservation.id,
                name=reservation.name,
                folioId=reservation.folio_id.id,
                folioSequence=reservation.folio_sequence,
                partnerId=reservation.partner_id.id if reservation.partner_id else None,
                partnerName=reservation.partner_name or None,
                boardServiceId=reservation.board_service_id.id
                if reservation.board_service_id
                else None,
                saleChannelId=reservation.sale_channel_origin_id.id
                if reservation.sale_channel_origin_id
                else None,
                agencyId=reservation.agency_id.id if reservation.agency_id else None,
                userId=reservation.user_id.id if reservation.user_id else None,
                checkin=datetime.combine(
                    reservation.checkin, datetime.min.time()
                ).isoformat(),
                checkout=datetime.combine(
                    reservation.checkout, datetime.min.time()
                ).isoformat(),
                arrivalHour=reservation.arrival_hour,
                departureHour=reservation.departure_hour,
                roomTypeId=reservation.room_type_id.id
                if reservation.room_type_id
                else None,
                preferredRoomId=reservation.preferred_room_id.id
                if reservation.preferred_room_id
                else None,
                pricelistId=reservation.pricelist_id.id
                if reservation.pricelist_id
                else None,
                adults=reservation.adults if reservation.adults else None,
                overbooking=reservation.overbooking,
                externalReference=reservation.external_reference
                if reservation.external_reference
                else None,
                stateCode=reservation.state,
                stateDescription=dict(
                    reservation.fields_get(["state"])["state"]["selection"]
                )[reservation.state],
                children=reservation.children if reservation.children else 0,
                readyForCheckin=reservation.ready_for_checkin,
                checkinPartnerCount=reservation.checkin_partner_count,
                allowedCheckout=reservation.allowed_checkout,
                isSplitted=reservation.splitted,
                pendingCheckinData=reservation.pending_checkin_data,
                createDate=create_date_local.isoformat(),
                createdBy=reservation.create_uid.name,
                segmentationId=reservation.segmentation_ids[0].id
                if reservation.segmentation_ids
                else None,
                toAssign=reservation.to_assign,
                reservationType=reservation.reservation_type,
                priceTotal=round(reservation.price_room_services_set, 2),
                priceTax=round(reservation.price_tax, 2),
                discount=round(reservation.discount, 2),
                servicesDiscount=round(reservation.services_discount, 2),
                commissionAmount=round(reservation.commission_amount, 2)
                if reservation.commission_amount
                else None,
                commissionPercent=round(reservation.commission_percent, 2)
                if reservation.commission_percent
                else None,
                priceOnlyServices=round(reservation.price_services, 2),
                priceOnlyRoom=round(reservation.price_total, 2),
                partnerRequests=reservation.partner_requests
                if reservation.partner_requests
                else None,
                nights=reservation.nights,
                numServices=len(reservation.service_ids)
                if reservation.service_ids
                else 0,
                isReselling=any(
                    line.is_reselling for line in reservation.reservation_line_ids
                ),
                isBlocked=reservation.blocked,
                cancelledReason=reservation.cancelled_reason
                if reservation.cancelled_reason
                else None,
                cancelDate=self._get_cancel_date_local(reservation),
            )
        return res

    def _get_cancel_date_local(self, reservation):
        # cancel_datetime is not cleared when a cancelled reservation is
        # confirmed again, so only trust it while the reservation is cancelled
        if reservation.state != "cancel" or not reservation.cancel_datetime:
            return None
        property_tz = pytz.timezone(reservation.pms_property_id.tz or "UTC")
        return (
            pytz.UTC.localize(reservation.cancel_datetime)
            .astimezone(property_tz)
            .isoformat()
        )

    def _create_vals_from_params(
        self, reservation_vals, reservation_data, reservation_id
    ):
        reservation = self.env["pms.reservation"].sudo().browse(reservation_id)
        if (
            reservation_data.preferredRoomId
            and reservation_data.preferredRoomId != reservation.preferred_room_id.id
        ):
            reservation_vals.update(
                {"preferred_room_id": reservation_data.preferredRoomId}
            )
        if (
            reservation_data.boardServiceId is not None
            and reservation_data.boardServiceId != reservation.board_service_id.id
        ):
            reservation_vals.update(
                {"board_service_id": reservation_data.boardServiceId or False}
            )
        if (
            reservation_data.pricelistId
            and reservation_data.pricelistId != reservation.pricelist_id.id
        ):
            reservation_vals.update({"pricelist_id": reservation_data.pricelistId})
        if reservation_data.adults and reservation_data.adults != reservation.adults:
            reservation_vals.update({"adults": reservation_data.adults})
        if (
            reservation_data.children is not None
            and reservation_data.children != reservation.children
        ):
            reservation_vals.update({"children": reservation_data.children})
        if (
            reservation_data.segmentationId is not None
            and reservation_data.segmentationId not in reservation.segmentation_ids.ids
        ):
            if reservation_data.segmentationId != 0:
                reservation_vals.update(
                    {"segmentation_ids": [(6, 0, [reservation_data.segmentationId])]}
                )
            else:
                reservation_vals.update({"segmentation_ids": [(5, 0, 0)]})
        if (
            reservation_data.roomTypeId
            and reservation_data.roomTypeId != reservation.room_type_id.id
        ):
            reservation_vals.update({"room_type_id": reservation_data.roomTypeId})
        if reservation_data.checkin and reservation_data.checkin != reservation.checkin:
            reservation_vals.update({"checkin": reservation_data.checkin})
        if (
            reservation_data.checkout
            and reservation_data.checkout != reservation.checkout
        ):
            reservation_vals.update({"checkout": reservation_data.checkout})
        if (
            reservation_data.partnerName
            and reservation_data.partnerName != reservation.partner_name
        ):
            reservation_vals.update({"partner_name": reservation_data.partnerName})
        if (
            reservation_data.partnerEmail
            and reservation_data.partnerEmail != reservation.email
        ):
            reservation_vals.update({"email": reservation_data.partnerEmail})
        if (
            reservation_data.partnerPhone
            and reservation_data.partnerPhone != reservation.mobile
        ):
            reservation_vals.update({"mobile": reservation_data.partnerPhone})
        if (
            reservation_data.partnerId
            and reservation_data.partnerId != reservation.partner_id.id
        ):
            if reservation_data.partnerId != 0:
                reservation_vals.update({"partner_id": reservation_data.partnerId})
            else:
                reservation_vals.update({"partner_id": False})
        if (
            reservation_data.partnerRequests is not None
            and reservation_data.partnerRequests != reservation.partner_requests
        ):
            reservation_vals.update(
                {"partner_requests": reservation_data.partnerRequests}
            )

        return reservation_vals

    @api.private
    # TODO: route changed because bug route CORS patch
    def update_reservation(self, reservation_id, reservation_data):
        reservation = self.env["pms.reservation"].sudo().browse(reservation_id)
        if not reservation.exists():
            raise MissingError(_("Reservation not found"))
        pms_api_check_access(user=self.env.user, records=reservation)
        reservation_vals = {}
        if reservation_data.reservationLines:
            reservation_lines_vals = []
            date_list = []
            for line_data in sorted(
                reservation_data.reservationLines,
                key=lambda x: datetime.strptime(x.date, "%Y-%m-%d"),
            ):
                date_line = datetime.strptime(line_data.date, "%Y-%m-%d").date()
                date_list.append(date_line)
                # 1- update values in existing lines
                reservation_line = (
                    self.env["pms.reservation.line"]
                    .sudo()
                    .search(
                        [
                            ("reservation_id", "=", reservation_id),
                            ("date", "=", date_line),
                        ]
                    )
                )
                if reservation_line:
                    line_vals = self._get_reservation_lines_mapped(
                        line_data, reservation_line
                    )
                    if line_vals:
                        reservation_lines_vals.append(
                            (1, reservation_line.id, line_vals)
                        )
                # 2- create new lines
                else:
                    line_vals = self._get_reservation_lines_mapped(line_data)
                    line_vals["date"] = line_data.date
                    reservation_lines_vals.append((0, False, line_vals))
            # 3- delete old lines:
            for line in reservation.reservation_line_ids.filtered(
                lambda rline: rline.date not in date_list
            ):
                reservation_lines_vals.append((2, line.id))
            if reservation_lines_vals:
                reservation_vals.update(
                    {
                        "reservation_line_ids": reservation_lines_vals,
                    }
                )
        self._update_reservation_state(reservation, reservation_data)

        reservation_vals = self._create_vals_from_params(
            reservation_vals,
            reservation_data,
            reservation_id,
        )

        service_cmds = []
        if (
            reservation_data.boardServiceId is not None
            or reservation_data.boardServices is not None
        ):
            for service in reservation.service_ids.filtered(
                lambda x: x.is_board_service
            ):
                service_cmds.append((2, service.id))

        if reservation_data.boardServices is not None:
            for bs in reservation_data.boardServices:
                service_line_cmds = []
                for line in bs.serviceLines:
                    service_line_cmds.append(
                        (
                            0,
                            False,
                            {
                                "price_unit": line.priceUnit,
                                "date": line.date,
                                "discount": line.discount,
                                "day_qty": line.quantity,
                                "auto_qty": True,
                            },
                        )
                    )
                service_cmds.append(
                    (
                        0,
                        False,
                        {
                            "product_id": bs.productId,
                            "is_board_service": True,
                            **self.env["pms.folio"]._board_guest_type_vals(
                                bs.productId, True
                            ),
                            "reservation_id": reservation_id,
                            "service_line_ids": service_line_cmds,
                        },
                    )
                )
        if service_cmds:
            reservation_vals.update({"service_ids": service_cmds})

        if reservation_vals and reservation_data.boardServices:
            reservation.with_context(skip_compute_board_service_ids=True).write(
                reservation_vals
            )
        elif reservation_vals:
            reservation.write(reservation_vals)

    def _update_reservation_state(self, reservation, reservation_data):
        if reservation_data.toAssign is not None and not reservation_data.toAssign:
            reservation.action_assign()
        if reservation_data.stateCode == "cancel":
            reservation.action_cancel()
        if reservation_data.stateCode == "confirm":
            reservation.action_confirm()
        if reservation_data.toCheckout is not None and reservation_data.toCheckout:
            reservation.action_reservation_checkout()
        if reservation_data.undoOnboard:
            reservation.action_undo_onboard()

    def _get_reservation_lines_mapped(self, origin_data, reservation_line=False):
        # Return dict witch reservation.lines values (only modified if line exist,
        # or all pass values if line not exist)
        line_vals = {}
        if origin_data.price and (
            not reservation_line
            or round(origin_data.price, 2) != round(reservation_line.price, 2)
        ):
            line_vals["price"] = origin_data.price
        if origin_data.discount is not None and (
            not reservation_line
            or round(origin_data.discount, 2) != round(reservation_line.discount, 2)
        ):
            line_vals["discount"] = origin_data.discount
        if origin_data.cancelDiscount is not None and (
            not reservation_line
            or round(origin_data.cancelDiscount, 2)
            != round(reservation_line.cancelDiscount, 2)
        ):
            line_vals["cancel_discount"] = origin_data.cancelDiscount
        if origin_data.roomId and (
            not reservation_line or origin_data.roomId != reservation_line.room_id.id
        ):
            line_vals["room_id"] = origin_data.roomId
        return line_vals

    # ----------------------------------------------------------------------------------
    # RESERVATION LINES-----------------------------------------------------------------
    # ----------------------------------------------------------------------------------

    @api.private
    def get_reservation_line(self, reservation_id):
        reservation = self.env["pms.reservation"].sudo().browse(reservation_id)
        if not reservation.exists():
            raise MissingError(_("Reservation not found"))
        pms_api_check_access(user=self.env.user, records=reservation)
        result_lines = []
        for reservation_line in reservation.reservation_line_ids:
            result_lines.append(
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
                )
            )
        return result_lines

    @api.private
    def create_reservation_line(self, reservation_id, reservation_line_info):
        reservation = self.env["pms.reservation"].sudo().browse(reservation_id)
        date = datetime.strptime(reservation_line_info.date, "%Y-%m-%d").date()
        if not reservation.exists():
            raise MissingError(_("Reservation not found"))
        pms_api_check_access(user=self.env.user, records=reservation)
        if not reservation_line_info.date or not reservation_line_info.price:
            raise MissingError(_("Date and price are required"))
        if (
            date != reservation.checkin - timedelta(days=1)
            and date != reservation.checkout
        ):
            raise MissingError(
                _("It is only allowed to create contiguous nights to the reservation")
            )
        vals = dict()
        vals.update(
            {
                "reservation_id": reservation.id,
                "date": date,
                "price": reservation_line_info.price,
                "room_id": reservation_line_info.roomId
                if reservation_line_info.roomId
                else reservation.preferred_room_id.id,
            }
        )
        self.env["pms.reservation.line"].sudo().create(vals)

    @api.private
    def delete_reservation_line(self, reservation_id, reservation_line_id):
        reservation = self.env["pms.reservation"].sudo().browse(reservation_id)
        if not reservation.exists():
            raise MissingError(_("Reservation not found"))
        pms_api_check_access(user=self.env.user, records=reservation)
        line = reservation.reservation_line_ids.filtered(
            lambda rline: rline.id == reservation_line_id
        )
        if line and (
            line.date == min(reservation.reservation_line_ids.mapped("date"))
            or line.date == max(reservation.reservation_line_ids.mapped("date"))
        ):
            line.unlink()
        else:
            raise MissingError(_("It was not possible to remove the reservation line"))

    @api.private
    def update_reservation_lines(
        self, _reservation_id, reservation_line_id, reservation_line_param
    ):
        if reservation_line_param.roomId:
            reservation_line_id = (
                self.env["pms.reservation.line"].sudo().browse(reservation_line_id)
            )
            if not reservation_line_id.exists():
                raise MissingError(_("Reservation Line not found"))
            pms_api_check_access(user=self.env.user, records=reservation_line_id)
            room = self.env["pms.room"].sudo().browse(reservation_line_param.roomId)
            if not room.exists():
                raise MissingError(_("Room not found"))
            pms_api_check_access(user=self.env.user, records=room)
            if room.pms_property_id != reservation_line_id.pms_property_id:
                raise MissingError(_("Room not found in the property"))
            reservation_line_id.room_id = reservation_line_param.roomId

    # ----------------------------------------------------------------------------------
    # RESERVATION SERVICES--------------------------------------------------------------
    # ----------------------------------------------------------------------------------

    @api.private
    def get_reservation_services(self, reservation_id):
        reservation = self.env["pms.reservation"].sudo().browse(reservation_id)
        if not reservation.exists():
            raise MissingError(_("Reservation not found"))
        pms_api_check_access(user=self.env.user, records=reservation)
        result_services = []
        for service in reservation.service_ids:
            service_lines = []
            for line in service.service_line_ids:
                service_lines.append(
                    PmsServiceLineInfo(
                        id=line.id,
                        date=datetime.combine(
                            line.date, datetime.min.time()
                        ).isoformat(),
                        priceUnit=line.price_unit,
                        discount=line.discount,
                        quantity=line.day_qty,
                    )
                )

            result_services.append(
                PmsServiceInfo(
                    id=service.id,
                    reservationId=service.reservation_id,
                    name=service.name or service.product_id.name,
                    productId=service.product_id.id,
                    quantity=service.product_qty,
                    priceTotal=round(service.price_total, 2),
                    priceSubtotal=round(service.price_subtotal, 2),
                    priceTaxes=round(service.price_tax, 2),
                    discount=round(service.discount, 2),
                    isBoardService=service.is_board_service,
                    serviceLines=service_lines,
                    isCancelPenalty=service.is_cancel_penalty,
                    boardServiceLineId=service.product_id.id
                    if service.board_guest_type
                    else None,
                )
            )
        return result_services

    @api.private
    def create_reservation_service(self, reservation_id, service_info):
        reservation = self.env["pms.reservation"].sudo().browse(reservation_id)
        if not reservation.exists():
            raise MissingError(_("Reservation not found"))
        pms_api_check_access(user=self.env.user, records=reservation)
        vals = {
            "product_id": service_info.productId,
            "reservation_id": reservation.id,
            "is_board_service": service_info.isBoardService or False,
            **self.env["pms.folio"]._board_guest_type_vals(
                service_info.productId, service_info.isBoardService
            ),
        }
        skip_compute_service_line_ids = False
        if service_info.serviceLines:
            skip_compute_service_line_ids = True
            vals["service_line_ids"] = [
                (
                    0,
                    False,
                    {
                        "date": line.date,
                        "price_unit": line.priceUnit,
                        "discount": line.discount or 0,
                        "day_qty": line.quantity,
                    },
                )
                for line in service_info.serviceLines
            ]
        service = (
            self.env["pms.service"]
            .sudo()
            .with_context(skip_compute_service_line_ids=skip_compute_service_line_ids)
            .create(vals)
        )

        return service.id

    # ----------------------------------------------------------------------------------
    # RESERVATION CHECKINS--------------------------------------------------------------
    # ----------------------------------------------------------------------------------

    @api.private
    def get_checkin_partners(self, reservation_id):
        reservation = self.env["pms.reservation"].sudo().browse(reservation_id)
        if not reservation.exists():
            raise MissingError(_("Reservation not found"))
        pms_api_check_access(user=self.env.user, records=reservation)
        checkin_partners = []
        PmsCheckinPartnerInfo = PmsCheckinPartnerInfoOutput
        if not reservation.exists():
            pass
        else:
            # TODO Review state draft
            # .filtered(
            #     lambda ch: ch.state != "dummy"
            # )
            pms_api_check_access(user=self.env.user, records=reservation)
            for checkin_partner in reservation.checkin_partner_ids:
                checkin_partners.append(
                    PmsCheckinPartnerInfo(
                        id=checkin_partner.id,
                        reservationId=checkin_partner.reservation_id.id,
                        partnerId=checkin_partner.partner_id.id
                        if checkin_partner.partner_id
                        else None,
                        name=checkin_partner.name if checkin_partner.name else "",
                        firstname=checkin_partner.firstname
                        if checkin_partner.firstname
                        else None,
                        lastname=checkin_partner.lastname
                        if checkin_partner.lastname
                        else None,
                        lastname2=checkin_partner.lastname2
                        if checkin_partner.lastname2
                        else None,
                        email=checkin_partner.email if checkin_partner.email else "",
                        mobile=checkin_partner.mobile if checkin_partner.mobile else "",
                        documentType=checkin_partner.document_type.id
                        if checkin_partner.document_type
                        else None,
                        documentNumber=checkin_partner.document_number
                        if checkin_partner.document_number
                        else None,
                        # documentExpeditionDate=datetime.combine(
                        #     checkin_partner.document_expedition_date,
                        #     datetime.min.time(),
                        # ).isoformat()
                        # if checkin_partner.document_expedition_date
                        # else None,
                        documentSupportNumber=(
                            checkin_partner._get_api_support_number() or None
                        ),
                        documentCountryId=checkin_partner.document_country_id.id
                        if checkin_partner.document_country_id
                        else None,
                        gender=checkin_partner.gender if checkin_partner.gender else "",
                        birthdate=datetime.combine(
                            checkin_partner.birthdate_date, datetime.min.time()
                        ).isoformat()
                        if checkin_partner.birthdate_date
                        else None,
                        residenceStreet=checkin_partner.street
                        if checkin_partner.street
                        else None,
                        zip=checkin_partner.zip if checkin_partner.zip else None,
                        residenceCity=checkin_partner.city
                        if checkin_partner.city
                        else None,
                        nationality=checkin_partner.nationality_id.id
                        if checkin_partner.nationality_id
                        else None,
                        countryState=checkin_partner.state_id.id
                        if checkin_partner.state_id
                        else None,
                        countryStateName=checkin_partner.state_id.name
                        if checkin_partner.state_id
                        else None,
                        countryId=checkin_partner.country_id.id
                        if checkin_partner.country_id
                        else None,
                        checkinPartnerState=checkin_partner.state,
                        signature=checkin_partner.signature
                        if checkin_partner.signature
                        else None,
                        **checkin_partner._get_api_minors_values(),
                    )
                )
        return checkin_partners

    @api.private
    def write_reservation_checkin_partner(
        self, reservation_id, checkin_partner_id, pms_checkin_partner_info
    ):
        checkin_partner = (
            self.env["pms.checkin.partner"]
            .sudo()
            .search(
                [
                    ("id", "=", checkin_partner_id),
                    ("reservation_id", "=", reservation_id),
                ]
            )
        )
        if not checkin_partner:
            raise MissingError(_("Checkin partner not found"))
        pms_api_check_access(user=self.env.user, records=checkin_partner)
        # Stored before the boarding branch below, which returns early: a
        # request that declares the unaccompanied minors and boards the guest at
        # once would otherwise lose the declaration and then be rejected for
        # missing the relationship the declaration waives.
        self._write_unaccompanied_minors(
            checkin_partner, pms_checkin_partner_info.unaccompaniedMinors
        )
        if (
            pms_checkin_partner_info.actionOnBoard
            and pms_checkin_partner_info.actionOnBoard is not None
        ):
            checkin_partner.action_on_board()
            return checkin_partner.id
        if not pms_checkin_partner_info.originInputData:
            pms_checkin_partner_info.originInputData = checkin_partner.origin_input_data
        checkin_partner.write(
            self.mapping_checkin_partner_values(
                pms_checkin_partner_info,
                checkin_partner.partner_id.id if checkin_partner.partner_id else False,
            )
        )
        self._write_responsible_relationship(pms_checkin_partner_info)

        return checkin_partner.id

    @api.private
    def get_reservations(self, pms_search_param):
        domain = list()
        res_reservations = []
        if pms_search_param.pmsPropertyId:
            domain.append(("pms_property_id", "=", pms_search_param.pmsPropertyId))
        if pms_search_param.toAssign:
            domain.append(("to_assign", "=", True))
            domain.append(("checkin", ">=", fields.Date.today()))
        if pms_search_param.ids:
            domain.append(("id", "in", pms_search_param.ids))
        if pms_search_param.createDateFrom and pms_search_param.createDateTo:
            domain.append(
                (
                    "create_date",
                    ">=",
                    datetime.strptime(
                        pms_search_param.createDateFrom, "%Y-%m-%d %H:%M:%S"
                    ),
                )
            )
            domain.append(
                (
                    "create_date",
                    "<=",
                    datetime.strptime(
                        pms_search_param.createDateTo, "%Y-%m-%d %H:%M:%S"
                    ),
                )
            )
        if pms_search_param.lastUpdateFrom:
            last_update = fields.Datetime.from_string(pms_search_param.lastUpdateFrom)
            domain.append(("write_date", ">=", last_update))
        if pms_search_param.cancelDateFrom or pms_search_param.cancelDateTo:
            domain.append(("state", "=", "cancel"))
        if pms_search_param.cancelDateFrom:
            domain.append(
                (
                    "cancel_datetime",
                    ">=",
                    datetime.strptime(
                        pms_search_param.cancelDateFrom, "%Y-%m-%d %H:%M:%S"
                    ),
                )
            )
        if pms_search_param.cancelDateTo:
            domain.append(
                (
                    "cancel_datetime",
                    "<=",
                    datetime.strptime(
                        pms_search_param.cancelDateTo, "%Y-%m-%d %H:%M:%S"
                    ),
                )
            )

        reservations = self.env["pms.reservation"].sudo().search(domain)
        pms_api_check_access(user=self.env.user, records=reservations)
        if not reservations:
            pass
        else:
            for reservation in reservations:
                property_tz = pytz.timezone(reservation.pms_property_id.tz or "UTC")
                create_date_local = pytz.UTC.localize(
                    reservation.create_date
                ).astimezone(property_tz)
                res_reservations.append(
                    PmsReservationInfo(
                        id=reservation.id,
                        name=reservation.name,
                        folioId=reservation.folio_id.id,
                        folioSequence=reservation.folio_sequence,
                        partnerId=reservation.partner_id.id
                        if reservation.partner_id
                        else None,
                        partnerName=reservation.partner_name or None,
                        boardServiceId=reservation.board_service_id.id
                        if reservation.board_service_id
                        else None,
                        saleChannelId=reservation.sale_channel_origin_id.id
                        if reservation.sale_channel_origin_id
                        else None,
                        agencyId=reservation.agency_id.id
                        if reservation.agency_id
                        else None,
                        userId=reservation.user_id.id if reservation.user_id else None,
                        checkin=datetime.combine(
                            reservation.checkin, datetime.min.time()
                        ).isoformat(),
                        checkout=datetime.combine(
                            reservation.checkout, datetime.min.time()
                        ).isoformat(),
                        arrivalHour=reservation.arrival_hour,
                        departureHour=reservation.departure_hour,
                        roomTypeId=reservation.room_type_id.id
                        if reservation.room_type_id
                        else None,
                        preferredRoomId=reservation.preferred_room_id.id
                        if reservation.preferred_room_id
                        else None,
                        pricelistId=reservation.pricelist_id.id
                        if reservation.pricelist_id
                        else None,
                        adults=reservation.adults if reservation.adults else None,
                        overbooking=reservation.overbooking,
                        externalReference=reservation.external_reference
                        if reservation.external_reference
                        else None,
                        stateCode=reservation.state,
                        stateDescription=dict(
                            reservation.fields_get(["state"])["state"]["selection"]
                        )[reservation.state],
                        children=reservation.children if reservation.children else None,
                        readyForCheckin=reservation.ready_for_checkin,
                        allowedCheckout=reservation.allowed_checkout,
                        isSplitted=reservation.splitted,
                        pendingCheckinData=reservation.pending_checkin_data,
                        createDate=create_date_local.isoformat(),
                        segmentationId=reservation.segmentation_ids[0].id
                        if reservation.segmentation_ids
                        else None,
                        toAssign=reservation.to_assign,
                        reservationType=reservation.reservation_type,
                        priceTotal=round(reservation.price_room_services_set, 2),
                        discount=round(reservation.discount, 2),
                        commissionAmount=round(reservation.commission_amount, 2)
                        if reservation.commission_amount
                        else None,
                        priceOnlyServices=round(reservation.price_services, 2),
                        priceOnlyRoom=round(reservation.price_total, 2),
                        cancelledReason=reservation.cancelled_reason
                        if reservation.cancelled_reason
                        else None,
                        cancelDate=self._get_cancel_date_local(reservation),
                    )
                )
        return res_reservations

    @api.private
    def get_reservations_for_partners_as_host(self, pms_partner_search_param):
        checkins = (
            self.env["pms.checkin.partner"]
            .sudo()
            .search([("partner_id", "=", pms_partner_search_param.id)])
        )
        pms_api_check_access(user=self.env.user, records=checkins)
        reservations = []
        if checkins:
            for checkin in checkins:
                reservation = (
                    self.env["pms.reservation"]
                    .sudo()
                    .search([("id", "=", checkin.reservation_id.id)])
                )
                reservations.append(
                    PmsReservationShortInfo(
                        id=reservation.id,
                        checkin=reservation.checkin.strftime("%d/%m/%Y"),
                        checkout=reservation.checkout.strftime("%d/%m/%Y"),
                        adults=reservation.adults,
                        priceTotal=round(reservation.price_room_services_set, 2),
                        stateCode=reservation.state,
                        paymentState=reservation.folio_payment_state,
                    )
                )
        return reservations

    @api.private
    def get_reservations_for_partner_as_customer(self, pms_partner_search_param):
        partnerReservations = (
            self.env["pms.reservation"]
            .sudo()
            .search(
                [
                    ("partner_id", "=", pms_partner_search_param.id),
                    ("pms_property_id", "in", self.env.user.pms_property_ids.ids),
                ]
            )
        )
        pms_api_check_access(user=self.env.user, records=partnerReservations)
        reservations = []
        for reservation in partnerReservations:
            reservations.append(
                PmsReservationShortInfo(
                    checkin=reservation.checkin.strftime("%d/%m/%Y"),
                    checkout=reservation.checkout.strftime("%d/%m/%Y"),
                    adults=reservation.adults,
                    priceTotal=round(reservation.price_room_services_set, 2),
                    stateCode=reservation.state,
                    paymentState=reservation.folio_payment_state,
                )
            )
        return reservations

    @api.private
    def create_reservation_checkin_partner(
        self, reservation_id, pms_checkin_partner_info
    ):
        reservation_rec = self.env["pms.reservation"].sudo().browse(reservation_id)
        if not reservation_rec.exists():
            raise MissingError(_("Reservation not found"))
        pms_api_check_access(user=self.env.user, records=reservation_rec)
        if any(
            reservation_rec.checkin_partner_ids.filtered(lambda ch: ch.state == "dummy")
        ):
            checkin_partner_last = max(
                reservation_rec.checkin_partner_ids.filtered(
                    lambda ch: ch.state == "dummy"
                )
            )
            checkin_partner_last.write(
                self.mapping_checkin_partner_values(
                    pms_checkin_partner_info,
                    checkin_partner_last.partner_id.id
                    if checkin_partner_last.partner_id
                    else False,
                )
            )
            self._write_unaccompanied_minors(
                checkin_partner_last, pms_checkin_partner_info.unaccompaniedMinors
            )
            return checkin_partner_last.id
        else:
            raise MissingError(
                _(
                    "This reservation has %(adults) adults and %(children) children"
                    " and already has %(checkins) checkins created"
                )
                % {
                    "adults": reservation_rec.adults,
                    "children": reservation_rec.children,
                    "checkins": len(reservation_rec.checkin_partner_ids),
                }
            )

    @api.private
    def delete_reservation_checkin_partner(self, reservation_id, checkin_partner_id):
        checkin_partner = (
            self.env["pms.checkin.partner"].sudo().browse(checkin_partner_id)
        )
        if not checkin_partner.exists():
            raise MissingError(_("Checkin partner not found"))
        pms_api_check_access(user=self.env.user, records=checkin_partner)
        checkin_partner.unlink()

    def _get_residence_state_id(self, state_id, country_id):
        """Drop a residence state that does not belong to the residence country.

        Zip and document autocompletion may suggest a state of another country
        (a foreign zip that also exists in Spain), which the app may not even
        show. The country is what the user chose, so the state goes. Spanish
        residents are left alone: their state is required (INE, SES) and visible.
        """
        if not state_id or not country_id:
            return state_id
        state = self.env["res.country.state"].browse(state_id)
        if (
            state.country_id.id == country_id
            or country_id == self.env.ref("base.es").id
        ):
            return state_id
        return False

    def _check_checkin_partner_user_contact(self, pms_checkin_partner_info, partner_id):
        # The check-in writes its email onto the linked contact, and the email of a
        # user's contact is the key of that user's password reset. Only the user
        # itself, or someone allowed to manage users, may link a guest to an
        # internal user's contact or change the email of any user's contact.
        new_partner_id = pms_checkin_partner_info.partnerId
        target = (
            self.env["res.partner"].sudo().browse(new_partner_id or partner_id).exists()
        )
        users = target.with_context(active_test=False).user_ids
        if (
            not users
            or self.env.uid in users.ids
            or self.env.user.has_group("base.group_erp_manager")
        ):
            return
        linking = new_partner_id and new_partner_id != partner_id
        if linking and users.filtered(lambda user: not user.share):
            raise werkzeug.exceptions.Forbidden()
        new_email = pms_checkin_partner_info.email
        if new_email and new_email != target.email:
            raise werkzeug.exceptions.Forbidden()

    @api.private
    def mapping_checkin_partner_values(
        self, pms_checkin_partner_info, partner_id=False
    ):
        self._check_checkin_partner_user_contact(pms_checkin_partner_info, partner_id)
        vals = {
            "firstname": pms_checkin_partner_info.firstname,
            "lastname": pms_checkin_partner_info.lastname,
            "lastname2": pms_checkin_partner_info.lastname2,
            "email": pms_checkin_partner_info.email,
            "mobile": pms_checkin_partner_info.mobile,
            "document_type": pms_checkin_partner_info.documentType,
            "document_number": pms_checkin_partner_info.documentNumber,
            "document_country_id": pms_checkin_partner_info.documentCountryId,
            "gender": pms_checkin_partner_info.gender,
            "street": pms_checkin_partner_info.residenceStreet,
            "nationality_id": pms_checkin_partner_info.nationality,
            "zip": pms_checkin_partner_info.zip,
            "city": pms_checkin_partner_info.residenceCity,
            "state_id": self._get_residence_state_id(
                pms_checkin_partner_info.countryState,
                pms_checkin_partner_info.countryId,
            ),
            "country_id": pms_checkin_partner_info.countryId,
            "origin_input_data": pms_checkin_partner_info.originInputData,
        }
        if (
            pms_checkin_partner_info.partnerId
            and pms_checkin_partner_info.partnerId != partner_id
        ):
            vals.update({"partner_id": pms_checkin_partner_info.partnerId})
        if pms_checkin_partner_info.documentExpeditionDate:
            document_expedition_date = datetime.strptime(
                pms_checkin_partner_info.documentExpeditionDate, "%d/%m/%Y"
            )
            document_expedition_date = document_expedition_date.strftime("%Y-%m-%d")
            vals.update({"document_expedition_date": document_expedition_date})
        else:
            vals.update({"document_expedition_date": False})
        if pms_checkin_partner_info.birthdate:
            birthdate = datetime.strptime(
                pms_checkin_partner_info.birthdate, "%d/%m/%Y"
            )
            birthdate = birthdate.strftime("%Y-%m-%d")
            vals.update({"birthdate_date": birthdate})
        else:
            vals.update({"birthdate_date": False})
        if pms_checkin_partner_info.signature:
            with tempfile.NamedTemporaryFile(delete=False) as f:
                f.write(base64.b64decode(pms_checkin_partner_info.signature))
                temp_path = f.name

            with open(temp_path, "rb") as f:
                signature_image = f.read()
            os.unlink(temp_path)

            vals.update({"signature": base64.b64encode(signature_image)})
        else:
            vals.update({"signature": False})
        # The relationship of minors with their responsible adult is data of
        # the Spanish guest registration (pms_l10n_es).
        ses_fields = self.env["pms.checkin.partner"]._fields
        if (
            pms_checkin_partner_info.relationship
            and "ses_partners_relationship" in ses_fields
        ):
            vals.update(
                {
                    "ses_partners_relationship": find_opposite_relationship(
                        pms_checkin_partner_info.relationship,
                    )
                }
            )
        if (
            pms_checkin_partner_info.responsibleCheckinPartnerId
            and "ses_related_checkin_partner_id" in ses_fields
        ):
            vals.update(
                {
                    "ses_related_checkin_partner_id": (
                        pms_checkin_partner_info.responsibleCheckinPartnerId
                    )
                }
            )
        return vals

    def _write_unaccompanied_minors(self, checkin_partner, unaccompanied_minors):
        """Store the unaccompanied minors declaration of the guest's folio.

        It is data of a country's guest registration: localization modules such
        as pms_api_rest_l10n_es store it, here it is ignored.
        """
        return

    def _write_responsible_relationship(self, pms_checkin_partner_info):
        """Store the relationship of the responsible adult with the minor.

        It is data of a country's guest registration: localization modules such
        as pms_api_rest_l10n_es store it, here it is ignored.
        """
        return

    @api.private
    def print_all_checkins(self, reservation_id):
        reservation = self.env["pms.reservation"].sudo().browse(reservation_id)
        if not reservation.exists():
            raise MissingError(_("Reservation not found"))
        pms_api_check_access(user=self.env.user, records=reservation)
        checkins = reservation.checkin_partner_ids.filtered(
            lambda x: x.state in ["precheckin", "onboard", "done"]
        )
        pdf = (
            self.env.ref("pms.action_traveller_report")
            .with_user(SUPERUSER_ID)
            ._render_qweb_pdf("pms.action_traveller_report", checkins.ids)[0]
        )
        base64EncodedStr = base64.b64encode(pdf)
        PmsResponse = PmsTransactionReportOutput
        return PmsResponse(binary=base64EncodedStr)

    @api.private
    def print_checkin(self, reservation_id, checkin_partner_id):
        reservation = self.env["pms.reservation"].sudo().browse(reservation_id)
        if not reservation.exists():
            raise MissingError(_("Reservation not found"))
        pms_api_check_access(user=self.env.user, records=reservation)
        checkin_partner = reservation.checkin_partner_ids.filtered(
            lambda x: x.id == checkin_partner_id
        )
        pdf = (
            self.env.ref("pms.action_traveller_report")
            .with_user(SUPERUSER_ID)
            ._render_qweb_pdf("pms.action_traveller_report", checkin_partner.id)[0]
        )
        base64EncodedStr = base64.b64encode(pdf)
        PmsResponse = PmsTransactionReportOutput
        return PmsResponse(binary=base64EncodedStr)

    @api.private
    def kelly_report(self, pms_report_search_param):
        pms_property_id = pms_report_search_param.pmsPropertyId
        pms_api_check_access(
            user=self.env.user,
            records=self.env["pms.property"].sudo().browse(pms_property_id),
        )
        date_from = fields.Date.from_string(pms_report_search_param.dateFrom)
        report_wizard = (
            self.env["kellysreport"]
            .sudo()
            .create(
                {
                    "date_start": date_from,
                    "pms_property_id": pms_property_id,
                }
            )
        )
        report_wizard.calculate_report()
        result = report_wizard._excel_export()
        file_name = result["xls_filename"]
        base64EncodedStr = result["xls_binary"]
        PmsResponse = PmsTransactionReportOutput
        return PmsResponse(fileName=file_name, binary=base64EncodedStr)

    @api.private
    def arrivals_report(self, pms_report_search_param):
        pms_property_id = pms_report_search_param.pmsPropertyId
        pms_api_check_access(
            user=self.env.user,
            records=self.env["pms.property"].sudo().browse(pms_property_id),
        )
        query = self.env.ref("pms_fastapi_legacy.sql_export_arrivals").sudo()
        if not query:
            raise MissingError(_("SQL query not found"))
        report_wizard = (
            self.env["sql.file.wizard"].sudo().create({"sql_export_id": query.id})
        )
        charge_params = {
            "x_date_from": pms_report_search_param.dateFrom,
            "x_pms_property_id": pms_property_id,
        }
        # The values of the parameters are written by name
        values = {
            prop["name"]: charge_params[prop["string"]]
            for prop in query.query_properties_definition
            if prop["string"] in charge_params
        }
        report_wizard.sudo().write({"query_properties": values})
        report_wizard.export_sql()
        file_name = report_wizard.file_name
        base64EncodedStr = report_wizard.binary_file
        PmsResponse = PmsTransactionReportOutput
        return PmsResponse(fileName=file_name, binary=base64EncodedStr)

    @api.private
    def departures_report(self, pms_report_search_param):
        pms_property_id = pms_report_search_param.pmsPropertyId
        pms_api_check_access(
            user=self.env.user,
            records=self.env["pms.property"].sudo().browse(pms_property_id),
        )

        query = self.env.ref("pms_fastapi_legacy.sql_export_departures").sudo()
        if not query:
            raise MissingError(_("SQL query not found"))
        if query.state == "draft":
            query.button_validate_sql_expression()
        report_wizard = (
            self.env["sql.file.wizard"].sudo().create({"sql_export_id": query.id})
        )
        charge_params = {
            "x_date_from": pms_report_search_param.dateFrom,
            "x_pms_property_id": pms_property_id,
        }
        # The values of the parameters are written by name
        values = {
            prop["name"]: charge_params[prop["string"]]
            for prop in query.query_properties_definition
            if prop["string"] in charge_params
        }
        report_wizard.sudo().write({"query_properties": values})

        report_wizard.export_sql()
        file_name = report_wizard.file_name
        base64EncodedStr = report_wizard.binary_file
        PmsResponse = PmsTransactionReportOutput
        return PmsResponse(fileName=file_name, binary=base64EncodedStr)

    @api.private
    # flake8: noqa: B950
    def wizard_states(self, reservation_id):
        reservation = self.env["pms.reservation"].sudo().browse(reservation_id)
        if not reservation.exists():
            raise MissingError(_("Reservation not found"))
        pms_api_check_access(user=self.env.user, records=reservation)
        today = datetime.now().strftime("%Y-%m-%d")
        # Values reused across the assistant messages below.
        partner_name = reservation.partner_name
        room_type_name = reservation.room_type_id.name
        room_name = reservation.preferred_room_id.name
        alt_rooms = reservation.count_alternative_free_rooms
        pending_checkin = reservation.pending_checkin_data
        pending_amount = reservation.folio_pending_amount
        penalty_amount = reservation.service_ids.filtered(
            lambda s: s.is_cancel_penalty
        ).price_total
        # Messages with singular/plural forms, resolved before building the list.
        if alt_rooms == 1:
            splitted_with_text = (
                _(
                    "It looks like %s has had to sleep in different rooms, but you can "
                    "move them to 1 available room."
                )
                % partner_name
            )
        else:
            splitted_with_text = _(
                "It looks like %(name)s has had to sleep in different rooms, but you "
                "can move them to %(count)s available rooms."
            ) % {"name": partner_name, "count": alt_rooms}
        if pending_checkin == 1:
            checkin_partial_text = _(
                "1 guest still needs to register their details. You can open the "
                "check-in assistant to complete the data."
            )
        else:
            checkin_partial_text = (
                _(
                    "%s guests still need to register their details. You can open the "
                    "check-in assistant to complete the data."
                )
                % pending_checkin
            )
        wizard_states = [
            {
                "code": "overbooking_with_availability",
                "title": _("Overbooking"),
                "domain": "["
                "('state', 'in', ['draft', 'confirm', 'arrival_delayed']), "
                "('overbooking', '=', True), "
                f"('checkin', '>=', '{today}'),"
                "('reservation_type', 'in', ['normal', 'staff'])"
                "]",
                "filtered": "lambda r: r.count_alternative_free_rooms",
                "text": _(
                    "It looks like a reservation came in without availability for %s."
                )
                % room_type_name,
                "priority": 100,
            },
            {
                "code": "overbooking_without_availability",
                "title": _("Overbooking"),
                "domain": "["
                "('state', 'in', ['draft', 'confirm', 'arrival_delayed']), "
                "('overbooking', '=', True), "
                f"('checkin', '>=', '{today}'),"
                "('reservation_type', 'in', ['normal', 'staff'])"
                "]",
                "filtered": "lambda r: r.count_alternative_free_rooms <= 0",
                "text": _(
                    "It looks like a reservation came in without availability for %s. "
                    "Unfortunately, there does not seem to be any room available with "
                    "enough capacity for this reservation."
                )
                % room_type_name,
                "priority": 150,
            },
            {
                "code": "splitted_without_availability",
                "title": _("Split"),
                "domain": "[('state', 'in', ['draft', 'confirm', 'arrival_delayed']),"
                "('splitted', '=', True),"
                f"('checkin', '>=', '{today}'),"
                "('reservation_type', 'in', ['normal', 'staff'])"
                "]",
                "filtered": "lambda r: r.count_alternative_free_rooms <= 0",
                "text": _(
                    "It looks like %s has had to sleep in different rooms, but there "
                    "is no room available to assign. You can try moving other "
                    "reservations to give them a single room."
                )
                % partner_name,
                "priority": 200,
            },
            {
                "code": "splitted_with_availability",
                "title": _("Split"),
                "domain": "[('state', 'in', ['draft', 'confirm', 'arrival_delayed']),"
                "('splitted', '=', True),"
                f"('checkin', '>=', '{today}'),"
                "('reservation_type', 'in', ['normal', 'staff'])"
                "]",
                "filtered": "lambda r: r.count_alternative_free_rooms",
                "text": splitted_with_text,
                "priority": 220,
            },
            {
                "code": "to_assign",
                "title": _("To assign"),
                "domain": "[('state', 'in', ['draft', 'confirm', 'arrival_delayed']),"
                "('to_assign', '=', True),"
                "('reservation_type', 'in', ['normal', 'staff']),"
                f"('checkin', '>=', '{today}'),"
                "]",
                "text": _(
                    "%(name)s's reservation has been assigned to room %(room)s. You "
                    "can confirm the room or change it to another one from here."
                )
                % {"name": partner_name, "room": room_name},
                "priority": 300,
            },
            {
                "code": "to_confirm",
                "title": _("To confirm"),
                "domain": "[('state', '=', 'draft'),"
                f"('checkin', '>=', '{today}'),"
                "('reservation_type', 'in', ['normal', 'staff']),"
                "]",
                "text": _(
                    "%s's reservation is pending confirmation. You can confirm it from "
                    "here."
                )
                % partner_name,
                "priority": 400,
            },
            {
                "code": "checkin_done_precheckin",
                "title": _("Arrival today"),
                "domain": "[('state', '=',  'confirm'),"
                f"('checkin', '=', '{today}'),"
                "('pending_checkin_data', '=', 0),"
                "('reservation_type', 'in', ['normal', 'staff'])"
                "]",
                "text": _(
                    "All guests in this reservation have their details registered. You "
                    "can check them in directly from here."
                ),
                "priority": 500,
            },
            {
                "code": "checkin_partial_precheckin",
                "title": _("Arrival today"),
                "domain": "[('state', '=',  'confirm'),"
                f"('checkin', '=', '{today}'),"
                "('pending_checkin_data', '>', 0),"
                "('checkin_partner_ids.state','=', 'precheckin'),"
                "('reservation_type', 'in', ['normal', 'staff'])"
                "]",
                "text": checkin_partial_text,
                "priority": 530,
            },
            {
                "code": "checkin_no_precheckin",
                "title": _("Arrival today"),
                "domain": "[('state', '=', 'confirm'),"
                f"('checkin', '=', '{today}'),"
                "('pending_checkin_data', '>', 0),"
                "('reservation_type', 'in', ['normal', 'staff'])"
                "]",
                "filtered": "lambda r: all([c.state in ('draft','dummy') "
                "for c in r.checkin_partner_ids]) ",
                "text": _("Register the guests' details from the check-in assistant."),
                "priority": 580,
            },
            {
                "code": "confirmed_without_payment_and_precheckin",
                "title": _("Future confirmed, unpaid and without pre-checkin"),
                "domain": "[('state', 'in', ['draft', 'confirm', 'arrival_delayed']),"
                "('reservation_type', 'in', ['normal', 'staff']),"
                f"('checkin', '>', '{today}'),"
                "('pending_checkin_data', '>', 0),"
                "('folio_payment_state', 'in', ['not_paid', 'partial'])"
                "]",
                "text": _(
                    "This reservation is pending payment and the guests still need to "
                    "register their details: you can send them a reminder from here."
                ),
                "priority": 600,
            },
            {
                "code": "confirmed_without_payment",
                "title": _("Future confirmed, unpaid"),
                "domain": "[('state', 'in', ['draft', 'confirm', 'arrival_delayed']),"
                "('reservation_type', 'in', ['normal', 'staff']),"
                f"('checkin', '>', '{today}'),"
                "('pending_checkin_data', '=', 0),"
                "('folio_payment_state', 'in', ['not_paid', 'partial'])"
                "]",
                "text": _(
                    "This reservation is pending payment. You can send a reminder from "
                    "here."
                ),
                "priority": 630,
            },
            {
                "code": "confirmed_without_precheckin",
                "title": _("Future confirmed, unpaid"),
                "domain": "[('state', 'in', ['draft', 'confirm', 'arrival_delayed']),"
                "('reservation_type', 'in', ['normal', 'staff']),"
                f"('checkin', '>', '{today}'),"
                "('pending_checkin_data', '>', 0),"
                "('folio_payment_state', 'in', ['paid', "
                "'overpayment','nothing_to_pay'])"
                "]",
                "text": _(
                    "This reservation does not have the guests' details registered. "
                    "You can send them a reminder from here."
                ),
                "priority": 660,
            },
            {
                "code": "cancelled",
                "title": _("Cancelled with charges and unpaid"),
                "domain": "[('state', '=', 'cancel'),"
                "('cancelled_reason', 'in',['late','noshow']),"
                "('folio_payment_state', 'in', ['not_paid', 'partial']),"
                "]",
                "filtered": "lambda r: r.service_ids.filtered("
                "lambda s: s.is_cancel_penalty and s.price_total > 0)",
                "text": _(
                    "%(name)s's reservation has been cancelled with a penalty of "
                    "%(amount).2f€. You can remove the penalty if it is not going to "
                    "be charged."
                )
                % {"name": partner_name, "amount": penalty_amount},
                "priority": 700,
            },
            {
                "code": "onboard_without_payment",
                "title": _("Pending payment (in-house)"),
                "domain": "[('state', 'in', ['onboard', 'departure_delayed']),"
                "('folio_payment_state', 'in', ['not_paid', 'partial'])"
                "]",
                "text": _(
                    "This reservation has a pending payment of %.2f. You can register "
                    "the payment from here."
                )
                % pending_amount,
                "priority": 800,
            },
            {
                "code": "done_without_payment",
                "title": _("Pending payment (past stays)"),
                "domain": "[('state', '=', 'done'),"
                "('folio_payment_state', 'in', ['not_paid', 'partial'])"
                "]",
                "text": _(
                    "This reservation has a pending charge of %.2f€. When you handle "
                    "the payment you can register it from here."
                )
                % pending_amount,
                "priority": 900,
            },
            {
                "code": "checkout",
                "title": _("Checkout"),
                "domain": "[('state', 'in', ['onboard', 'departure_delayed']),"
                f"('checkout', '=', '{today}'),"
                "]",
                "text": _(
                    "Reservation ready for checkout. You can check out directly from "
                    "here."
                ),
                "priority": 1000,
            },
        ]
        # We order the states by priority and return the first
        # state whose domain meets the reservation;
        # if the state also has the key 'filtered,'
        # it must also meet that filter.

        sorted_wizard_states = sorted(wizard_states, key=lambda x: x["priority"])
        for state in sorted_wizard_states:
            domain = Domain.AND(
                [[("id", "=", reservation_id)], safe_eval(state["domain"])]
            )
            if self.env["pms.reservation"].sudo().search_count(domain):
                if state.get("filtered") and not self.env[
                    "pms.reservation"
                ].sudo().browse(reservation_id).filtered(safe_eval(state["filtered"])):
                    continue

                return PmsWizardStateInfo(
                    code=state["code"],
                    title=state["title"],
                    text=state["text"],
                )

        return PmsWizardStateInfo(
            code="",
            title="",
            text="",
        )

    # PUBLIC ENDPOINTS
    @api.private
    def get_reservation_public_info(self, reservation_id, token):
        # variable initialization
        folio_room_types_description_list = list()
        folio_checkin_partner_names = list()
        num_checkins = 0

        # check if the folio exists
        reservation_record = self.env["pms.reservation"].sudo().browse(reservation_id)
        if not reservation_record.exists():
            raise MissingError(_("Reservation not found"))

        # check if the reservation is accessible
        try:
            reservation_record = CustomerPortal._document_check_access(
                self,
                "pms.reservation",
                reservation_id,
                access_token=token,
            )
        except AccessError as err:
            raise MissingError(_("Reservation not found")) from err

        reservation_checkin_partner_names = []
        reservation_checkin_partners = []
        num_checkins += len(reservation_record.checkin_partner_ids)
        folio_room_types_description_list.append(reservation_record.room_type_id.name)

        # iterate checkin partner names completed
        for checkin_partner in reservation_record.checkin_partner_ids:
            reservation_checkin_partners.append(
                PmsCheckinPartnerInfo(
                    id=checkin_partner.id,
                    checkinPartnerState=checkin_partner.state,
                )
            )
            is_mandatory_fields = True
            if checkin_partner.state not in ["precheckin", "onboard", "done"]:
                is_mandatory_fields = False
            if is_mandatory_fields:
                reservation_checkin_partner_names.append(checkin_partner.firstname)
                folio_checkin_partner_names.append(checkin_partner.firstname)

        # append reservation public info
        reservation_share_url = precheckin_share_url(
            self.env,
            "precheckin-reservation",
            reservation_record.id,
            token,
            lang=reservation_record.folio_id.lang,
        )
        reservations = [
            PmsReservationPublicInfo(
                roomTypeName=reservation_record.room_type_id.name,
                checkinNamesCompleted=reservation_checkin_partner_names,
                # Same datamodel as the one the folio endpoint fills, so it
                # carries the same field: a caller should not have to know
                # which of the two endpoints it happened to call to find out
                # where the share URL of a reservation lives.
                shareUrl=reservation_share_url,
                nights=reservation_record.nights,
                checkin=datetime.combine(
                    reservation_record.checkin, datetime.min.time()
                ).isoformat(),
                checkout=datetime.combine(
                    reservation_record.checkout, datetime.min.time()
                ).isoformat(),
                adults=reservation_record.adults,
                children=reservation_record.children,
                reservationReference=reservation_record.name,
                checkinPartners=reservation_checkin_partners,
                reservationAmount=reservation_record.price_total,
            )
        ]
        ine_category = reservation_record.pms_property_id._get_api_ine_category()
        pms_property_name = reservation_record.pms_property_id.name
        # An empty field reads as False, which the String fields of the answer
        # reject, failing the whole page
        pms_property_street = reservation_record.pms_property_id.street or ""
        pms_property_city = reservation_record.pms_property_id.city or ""
        pms_property_zip = reservation_record.pms_property_id.zip or ""
        pms_property_state = (
            reservation_record.pms_property_id.state_id.name
            if reservation_record.pms_property_id.state_id
            else ""
        )
        pms_property_image = url_image_pms_api_rest(
            "pms.property",
            reservation_record.pms_property_id.id,
            "hotel_image_pms_api_rest",
        )
        if reservation_record.preferred_room_id.address_is_independent:
            pms_property_name = reservation_record.preferred_room_id.name
            pms_property_street = reservation_record.preferred_room_id.street or ""
            pms_property_city = reservation_record.preferred_room_id.city or ""
            pms_property_zip = reservation_record.preferred_room_id.zip or ""
            pms_property_state = (
                reservation_record.preferred_room_id.state_id.name or ""
            )
            pms_room_image = url_image_pms_api_rest(
                "pms.room",
                reservation_record.preferred_room_id.id,
                "image_1920",
            )
            if pms_room_image != "":
                pms_property_image = pms_room_image

        return PmsFolioPublicInfo(
            pmsPropertyName=pms_property_name,
            pmsPropertyStreet=pms_property_street,
            pmsPropertyCity=pms_property_city,
            pmsPropertyZip=pms_property_zip,
            pmsPropertyState=pms_property_state,
            pmsPropertyPhoneNumber=reservation_record.pms_property_id.phone or "",
            pmsPropertyLogo=url_image_pms_api_rest(
                "pms.property",
                reservation_record.pms_property_id.id,
                "logo",
            ),
            pmsPropertyIneCategory=ine_category,
            pmsPropertyImage=pms_property_image,
            pmsPropertyIsOCRAvailable=True
            if reservation_record.pms_property_id.ocr_checkin_supplier
            else False,
            pmsPropertyPrivacyPolicy=remove_html_tags(
                reservation_record.pms_property_id.privacy_policy
            )
            if reservation_record.pms_property_id.privacy_policy
            else "",
            pmsCompanyName=reservation_record.pms_property_id.company_id.name,
            pmsPropertyId=reservation_record.pms_property_id.id,
            folioPartnerName=reservation_record.folio_id.partner_name or "",
            reservations=reservations,
            shareUrl=reservation_share_url,
            cardexWarning=reservation_record.pms_property_id.cardex_warning
            if reservation_record.pms_property_id.cardex_warning
            else "",
        )

    @api.private
    def get_checkin_partner_by_doc_number(
        self, reservation_id, token, document_type, document_number
    ):
        reservation_record = self.env["pms.reservation"].sudo().browse(reservation_id)
        if not reservation_record:
            raise MissingError(_("Folio not found"))
        # check if the reservation is accessible
        try:
            CustomerPortal._document_check_access(
                self,
                "pms.reservation",
                reservation_record.id,
                access_token=token,
            )
        except AccessError as err:
            raise MissingError(_("Reservation not found")) from err

        doc_type = (
            self.env["res.partner.id_category"]
            .sudo()
            .search([("id", "=", document_type)])
        )
        # Clean Document number
        document_number = re.sub(r"[^a-zA-Z0-9]", "", document_number).upper()
        partner = (
            self.env["pms.checkin.partner"]
            .sudo()
            ._get_partner_by_document(document_number, doc_type)
        )
        partners = []
        if partner:
            doc_record = partner.id_numbers.filtered(
                lambda doc: doc.category_id.id == doc_type.id
            )

            document_numbers_in_reservation = (
                reservation_record.checkin_partner_ids.filtered(
                    lambda x: x.document_type.id == doc_type.id
                    and x.document_number == document_number
                )
            )

            partners.append(
                PmsCheckinPartnerInfo(
                    # partner id
                    partnerId=partner.id,
                    # names
                    firstname="#" if partner.firstname else None,
                    lastname="#" if partner.lastname else None,
                    lastname2="#" if partner.lastname2 else None,
                    # contact
                    email="#" if partner.email else None,
                    mobile="#" if partner.mobile else None,
                    # document info
                    documentCountryId=doc_record.country_id.id
                    if doc_record.country_id.id
                    else None,
                    documentType=doc_type.id if doc_type.id else None,
                    documentNumber="#" if doc_record.name else None,
                    # documentExpeditionDate=datetime.utcfromtimestamp(0).isoformat()
                    # if doc_record.valid_from
                    # else None,
                    documentSupportNumber="#"
                    if doc_record._get_api_support_number()
                    else None,
                    # personal info
                    gender="#" if partner.gender else None,
                    birthdate=datetime.utcfromtimestamp(0).isoformat()
                    if partner.birthdate_date
                    else None,
                    # nationality
                    nationality=-1 if partner.nationality_id.id else None,
                    # residence info
                    countryId=partner.residence_partner_id.country_id.id
                    if partner.residence_partner_id
                    else None,
                    residenceStreet="#"
                    if partner.residence_partner_id.street
                    else None,
                    zip="#" if partner.residence_partner_id.zip else None,
                    residenceCity="#" if partner.residence_partner_id.city else None,
                    countryState=-1
                    if partner.residence_partner_id.state_id.id
                    else None,
                    # is already in reservation
                    isAlreadyInReservation=True
                    if document_numbers_in_reservation
                    else False,
                )
            )
        return partners

    @api.private
    # flake8: noqa: C901
    def patch_checkin_partner(
        self, reservation_id, token, checkin_partner_id, pms_checkin_partner_info
    ):
        reservation_record = self.env["pms.reservation"].sudo().browse(reservation_id)
        if not reservation_record:
            raise MissingError(_("Folio not found"))
        # check if the reservation is accessible
        try:
            CustomerPortal._document_check_access(
                self,
                "pms.reservation",
                reservation_record.id,
                access_token=token,
            )
        except AccessError as err:
            raise MissingError(_("Reservation not found")) from err

        partner_record = False
        # search checkin partner by id
        checkin_partner_record = (
            self.env["pms.checkin.partner"].sudo().browse(checkin_partner_id)
        )
        # Only the guests of the reservation the token opens can be changed.
        if (
            not checkin_partner_record.exists()
            or checkin_partner_record.reservation_id != reservation_record
        ):
            raise MissingError(_("Reservation not found"))
        if pms_checkin_partner_info.partnerId:
            # search partner by api_rest_id
            partner_record = (
                self.env["res.partner"]
                .sudo()
                .browse(pms_checkin_partner_info.partnerId)
            )
            # A public request never links a guest to an internal user's contact.
            if partner_record.with_context(active_test=False).user_ids.filtered(
                lambda user: not user.share
            ):
                raise werkzeug.exceptions.Forbidden()

        # partner
        if partner_record:
            checkin_partner_record.partner_id = partner_record.id
        # document info
        if pms_checkin_partner_info.documentCountryId:
            checkin_partner_record.document_country_id = (
                pms_checkin_partner_info.documentCountryId
            )
        if (
            pms_checkin_partner_info.documentNumber
            and pms_checkin_partner_info.documentType
        ):
            checkin_partner_record.write(
                {
                    "document_type": pms_checkin_partner_info.documentType,
                    "document_number": pms_checkin_partner_info.documentNumber,
                }
            )
        if pms_checkin_partner_info.documentExpeditionDate:
            checkin_partner_record.document_expedition_date = (
                pms_checkin_partner_info.documentExpeditionDate
            )
        if pms_checkin_partner_info.documentSupportNumber:
            checkin_partner_record._set_api_support_number(
                pms_checkin_partner_info.documentSupportNumber
            )
        # origin input data
        if pms_checkin_partner_info.originInputData:
            checkin_partner_record.origin_input_data = (
                pms_checkin_partner_info.originInputData
            )
        # name
        if pms_checkin_partner_info.firstname:
            checkin_partner_record.firstname = pms_checkin_partner_info.firstname
        if pms_checkin_partner_info.lastname:
            checkin_partner_record.lastname = pms_checkin_partner_info.lastname
        if pms_checkin_partner_info.lastname2:
            checkin_partner_record.lastname2 = pms_checkin_partner_info.lastname2
        # personal info
        if pms_checkin_partner_info.birthdate:
            checkin_partner_record.birthdate_date = pms_checkin_partner_info.birthdate
        if pms_checkin_partner_info.gender:
            checkin_partner_record.gender = pms_checkin_partner_info.gender
        # nationality
        if pms_checkin_partner_info.nationality:
            checkin_partner_record.nationality_id = pms_checkin_partner_info.nationality
        # residence info: country and state are written together, so a state
        # sent or stored for another country cannot reject the save
        if pms_checkin_partner_info.countryId or pms_checkin_partner_info.countryState:
            country_id = (
                pms_checkin_partner_info.countryId
                or checkin_partner_record.country_id.id
            )
            checkin_partner_record.write(
                {
                    "country_id": country_id,
                    "state_id": self._get_residence_state_id(
                        pms_checkin_partner_info.countryState
                        or checkin_partner_record.state_id.id,
                        country_id,
                    ),
                }
            )
        if pms_checkin_partner_info.zip:
            checkin_partner_record.zip = pms_checkin_partner_info.zip
        if pms_checkin_partner_info.residenceCity:
            checkin_partner_record.city = pms_checkin_partner_info.residenceCity
        if pms_checkin_partner_info.residenceStreet:
            checkin_partner_record.street = pms_checkin_partner_info.residenceStreet
        # contact
        if pms_checkin_partner_info.email:
            # The email of a user's contact is the key of that user's password
            # reset: a public request cannot set a new one.
            linked = checkin_partner_record.partner_id
            if (
                pms_checkin_partner_info.email != linked.email
                and linked.with_context(active_test=False).user_ids
            ):
                raise werkzeug.exceptions.Forbidden()
            checkin_partner_record.email = pms_checkin_partner_info.email
        if pms_checkin_partner_info.mobile:
            checkin_partner_record.mobile = pms_checkin_partner_info.mobile
        # signature
        if pms_checkin_partner_info.signature:
            with tempfile.NamedTemporaryFile(delete=False) as f:
                f.write(base64.b64decode(pms_checkin_partner_info.signature))
                temp_path = f.name

            with open(temp_path, "rb") as f:
                signature_image = f.read()
            os.unlink(temp_path)

            checkin_partner_record.signature = base64.b64encode(signature_image)
        else:
            checkin_partner_record.signature = False
        # legal representative
        if (
            pms_checkin_partner_info.documentLegalRepresentative
            and pms_checkin_partner_info.relationship
            # Data of the Spanish guest registration (pms_l10n_es)
            and "ses_partners_relationship" in self.env["pms.checkin.partner"]._fields
        ):
            folio_id = (
                self.env["pms.reservation"].sudo().browse(reservation_id).folio_id.id
            )
            record_checkin_partner_legal_representative = (
                self.env["pms.checkin.partner"]
                .sudo()
                .search(
                    [
                        (
                            "document_number",
                            "=",
                            pms_checkin_partner_info.documentLegalRepresentative,
                        ),
                        (
                            "folio_id",
                            "=",
                            folio_id,
                        ),
                    ],
                    limit=1,
                )
            )
            if record_checkin_partner_legal_representative:
                checkin_partner_record.write(
                    {
                        "ses_related_checkin_partner_id": (
                            record_checkin_partner_legal_representative.id
                        ),
                        "ses_partners_relationship": find_opposite_relationship(
                            pms_checkin_partner_info.relationship
                        ),
                    }
                )
                record_checkin_partner_legal_representative.write(
                    {
                        "ses_partners_relationship": (
                            pms_checkin_partner_info.relationship
                        ),
                    }
                )

    @api.private
    def are_there_adults_registered_in_folio(
        self, reservation_id, token, checkin_partner_search_params
    ):
        # check if the reservation exists
        reservation_record = self.env["pms.reservation"].sudo().browse(reservation_id)
        if not reservation_record.exists():
            raise MissingError(_("Reservation not found"))

        # check if the reservation is accessible
        try:
            CustomerPortal._document_check_access(
                self,
                "pms.reservation",
                reservation_record.id,
                access_token=token,
            )
        except AccessError as err:
            raise MissingError(_("Folio not found")) from err

        if checkin_partner_search_params.documentNumber:
            adults = reservation_record.folio_id.checkin_partner_ids.filtered(
                lambda x: x.document_number
                == checkin_partner_search_params.documentNumber
                and is_adult(x.birthdate_date)
            )
            if adults:
                rdo = True
            else:
                rdo = False
        else:
            adults = reservation_record.folio_id.checkin_partner_ids.filtered(
                lambda x: is_adult(x.birthdate_date)
            )
            if adults:
                rdo = True
            else:
                rdo = False
        return rdo
