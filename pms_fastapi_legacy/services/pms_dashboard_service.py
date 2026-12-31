from datetime import datetime
from typing import Annotated

from fastapi import Depends
from pytz import UTC, timezone

from odoo import _, api, fields, models
from odoo.exceptions import MissingError

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv

from ..dependencies import legacy_input
from ..pms_api_rest_utils import pms_api_check_access
from ..router import legacy_route
from ..schemas.pms_dashboard import (
    PmsDashboardDailyBilling,
    PmsDashboardNumericResponse,
    PmsDashboardPendingReservations,
    PmsDashboardRangeDatesSearchParam,
    PmsDashboardReservationsBySaleChannel,
    PmsDashboardSearchParam,
    PmsDashboardStateRooms,
)
from ..schemas.pms_folio import PmsFolioSearchParam, PmsFolioShortInfo

SERVICE = "pms.dashboard.service"


@legacy_route(
    "GET",
    ["/dashboard/pending-reservations"],
    response_model=list[PmsDashboardPendingReservations],
)
async def get_pending_reservations(
    env: AuthenticatedEnv,
    pms_dashboard_search_param: Annotated[
        PmsDashboardRangeDatesSearchParam,
        Depends(legacy_input(PmsDashboardRangeDatesSearchParam)),
    ],
):
    return env[SERVICE].get_pending_reservations(pms_dashboard_search_param)


@legacy_route(
    "GET", ["/dashboard/occupancy"], response_model=PmsDashboardNumericResponse
)
async def get_occupancy(
    env: AuthenticatedEnv,
    pms_dashboard_search_param: Annotated[
        PmsDashboardSearchParam, Depends(legacy_input(PmsDashboardSearchParam))
    ],
):
    return env[SERVICE].get_occupancy(pms_dashboard_search_param)


@legacy_route(
    "GET", ["/dashboard/state-rooms"], response_model=list[PmsDashboardStateRooms]
)
async def get_state_rooms(
    env: AuthenticatedEnv,
    pms_dashboard_search_param: Annotated[
        PmsDashboardRangeDatesSearchParam,
        Depends(legacy_input(PmsDashboardRangeDatesSearchParam)),
    ],
):
    return env[SERVICE].get_state_rooms(pms_dashboard_search_param)


@legacy_route(
    "GET",
    ["/dashboard/reservations-by-sale-channel"],
    response_model=list[PmsDashboardStateRooms],
)
async def get_reservations_by_sale_channel(
    env: AuthenticatedEnv,
    pms_dashboard_search_param: Annotated[
        PmsDashboardRangeDatesSearchParam,
        Depends(legacy_input(PmsDashboardRangeDatesSearchParam)),
    ],
):
    return env[SERVICE].get_reservations_by_sale_channel(pms_dashboard_search_param)


@legacy_route("GET", ["/dashboard/billing"], response_model=PmsDashboardNumericResponse)
async def get_billing(
    env: AuthenticatedEnv,
    pms_dashboard_search_param: Annotated[
        PmsDashboardSearchParam, Depends(legacy_input(PmsDashboardSearchParam))
    ],
):
    return env[SERVICE].get_billing(pms_dashboard_search_param)


@legacy_route("GET", ["/dashboard/adr"], response_model=PmsDashboardNumericResponse)
async def get_adr(
    env: AuthenticatedEnv,
    pms_dashboard_search_param: Annotated[
        PmsDashboardRangeDatesSearchParam,
        Depends(legacy_input(PmsDashboardRangeDatesSearchParam)),
    ],
):
    return env[SERVICE].get_adr(pms_dashboard_search_param)


@legacy_route("GET", ["/dashboard/revpar"], response_model=PmsDashboardNumericResponse)
async def get_revpar(
    env: AuthenticatedEnv,
    pms_dashboard_search_param: Annotated[
        PmsDashboardRangeDatesSearchParam,
        Depends(legacy_input(PmsDashboardRangeDatesSearchParam)),
    ],
):
    return env[SERVICE].get_revpar(pms_dashboard_search_param)


@legacy_route(
    "GET", ["/dashboard/new-folios"], response_model=PmsDashboardNumericResponse
)
async def get_number_of_new_folios(
    env: AuthenticatedEnv,
    pms_dashboard_search_param: Annotated[
        PmsDashboardSearchParam, Depends(legacy_input(PmsDashboardSearchParam))
    ],
):
    return env[SERVICE].get_number_of_new_folios(pms_dashboard_search_param)


@legacy_route(
    "GET", ["/dashboard/overnights"], response_model=PmsDashboardNumericResponse
)
async def get_overnights(
    env: AuthenticatedEnv,
    pms_dashboard_search_param: Annotated[
        PmsDashboardSearchParam, Depends(legacy_input(PmsDashboardSearchParam))
    ],
):
    return env[SERVICE].get_overnights(pms_dashboard_search_param)


@legacy_route(
    "GET",
    ["/dashboard/cancelled-overnights"],
    response_model=PmsDashboardNumericResponse,
)
async def get_cancelled_overnights(
    env: AuthenticatedEnv,
    pms_dashboard_search_param: Annotated[
        PmsDashboardSearchParam, Depends(legacy_input(PmsDashboardSearchParam))
    ],
):
    return env[SERVICE].get_cancelled_overnights(pms_dashboard_search_param)


@legacy_route(
    "GET", ["/dashboard/overbookings"], response_model=PmsDashboardNumericResponse
)
async def get_overbookings(
    env: AuthenticatedEnv,
    pms_dashboard_search_param: Annotated[
        PmsDashboardSearchParam, Depends(legacy_input(PmsDashboardSearchParam))
    ],
):
    return env[SERVICE].get_overbookings(pms_dashboard_search_param)


@legacy_route(
    "GET", ["/dashboard/occupied-rooms"], response_model=list[PmsDashboardStateRooms]
)
async def get_occupied_rooms(
    env: AuthenticatedEnv,
    pms_dashboard_search_param: Annotated[
        PmsDashboardRangeDatesSearchParam,
        Depends(legacy_input(PmsDashboardRangeDatesSearchParam)),
    ],
):
    return env[SERVICE].get_occupied_rooms(pms_dashboard_search_param)


@legacy_route(
    "GET", ["/dashboard/daily-billings"], response_model=list[PmsDashboardStateRooms]
)
async def get_daily_billings(
    env: AuthenticatedEnv,
    pms_dashboard_search_param: Annotated[
        PmsDashboardRangeDatesSearchParam,
        Depends(legacy_input(PmsDashboardRangeDatesSearchParam)),
    ],
):
    return env[SERVICE].get_daily_billings(pms_dashboard_search_param)


@legacy_route(
    "GET", ["/dashboard/last-received-folios"], response_model=list[PmsFolioShortInfo]
)
async def get_last_received_folios(
    env: AuthenticatedEnv,
    pms_folio_search_param: Annotated[
        PmsFolioSearchParam, Depends(legacy_input(PmsFolioSearchParam))
    ],
):
    return env[SERVICE].get_last_received_folios(pms_folio_search_param)


@legacy_route("GET", ["/dashboard/num-last-received-folios"])
async def get_num_last_received_folios(
    env: AuthenticatedEnv,
    pms_folio_search_param: Annotated[
        PmsFolioSearchParam, Depends(legacy_input(PmsFolioSearchParam))
    ],
):
    return env[SERVICE].get_num_last_received_folios(pms_folio_search_param)


class PmsDashboardServices(models.AbstractModel):
    _name = "pms.dashboard.service"
    _description = "Legacy PMS API service: dashboard"

    @api.private
    def get_pending_reservations(self, pms_dashboard_search_param):
        pms_api_check_access(
            user=self.env.user,
            records=self.env["pms.property"]
            .sudo()
            .browse(pms_dashboard_search_param.pmsPropertyId),
        )
        dateFrom = fields.Date.from_string(pms_dashboard_search_param.dateFrom)
        dateTo = fields.Date.from_string(pms_dashboard_search_param.dateTo)

        # If you modify this SQL you must modify the get_folios service
        # in pms_folio_service.py
        self.env.cr.execute(
            """
            SELECT
            d.date,
            SUM(CASE WHEN r.checkin = d.date
            AND r.state IN ('confirm', 'arrival_delayed')
            THEN 1 ELSE 0
            END) AS reservations_pending_arrival,
            SUM(CASE WHEN r.checkin = d.date AND r.state = 'onboard' THEN 1 ELSE 0
            END) AS
            reservations_on_board,
            SUM(CASE WHEN r.checkout = d.date AND r.state NOT IN ('cancel', 'done')
            THEN 1 ELSE 0
            END) AS reservations_pending_departure,
            SUM(CASE WHEN r.checkout = d.date AND r.state = 'done' THEN 1 ELSE 0 END)
            AS reservations_completed
            FROM ( SELECT CURRENT_DATE + date AS date
            FROM generate_series(date %s - CURRENT_DATE, date %s - CURRENT_DATE) date) d
            LEFT JOIN pms_reservation r
            ON (r.checkin = d.date OR r.checkout = d.date)
            AND r.pms_property_id = %s
            AND r.reservation_type != 'out'
            GROUP BY d.date
            ORDER BY d.date;
            """,
            (
                dateFrom,
                dateTo,
                pms_dashboard_search_param.pmsPropertyId,
            ),
        )

        result = self.env.cr.dictfetchall()
        pending_reservations = []
        DashboardPendingReservations = PmsDashboardPendingReservations

        for item in result:
            pending_reservations.append(
                DashboardPendingReservations(
                    date=datetime.combine(
                        item["date"], datetime.min.time()
                    ).isoformat(),
                    pendingArrivalReservations=item["reservations_pending_arrival"]
                    if item["reservations_pending_arrival"]
                    else 0,
                    completedArrivalReservations=item["reservations_on_board"]
                    if item["reservations_on_board"]
                    else 0,
                    pendingDepartureReservations=item["reservations_pending_departure"]
                    if item["reservations_pending_departure"]
                    else 0,
                    completedDepartureReservations=item["reservations_completed"]
                    if item["reservations_completed"]
                    else 0,
                )
            )
        return pending_reservations

    @api.private
    def get_occupancy(self, pms_dashboard_search_param):
        pms_api_check_access(
            user=self.env.user,
            records=self.env["pms.property"]
            .sudo()
            .browse(pms_dashboard_search_param.pmsPropertyId),
        )
        date_occupancy = fields.Date.from_string(pms_dashboard_search_param.date)

        self.env.cr.execute(
            """
            SELECT CEIL(l.num * 100.00 / tr.num_total_rooms)  AS occupancy
            FROM
            (
                SELECT COUNT(1) num_total_rooms
                FROM pms_room
                WHERE pms_property_id = %s
                AND active
            ) tr,
            (
                SELECT COUNT(1) num
                FROM pms_reservation_line l
                INNER JOIN pms_reservation r  ON r.id = l.reservation_id
                WHERE r.reservation_type NOT IN ('out', 'staff')
                AND l.occupies_availability = true
                AND l.state != 'cancel'
                AND l.date = %s
                AND r.pms_property_id = %s
            ) l
            """,
            (
                pms_dashboard_search_param.pmsPropertyId,
                date_occupancy,
                pms_dashboard_search_param.pmsPropertyId,
            ),
        )

        result = self.env.cr.dictfetchall()
        DashboardNumericResponse = PmsDashboardNumericResponse

        return DashboardNumericResponse(
            value=result[0]["occupancy"] if result[0]["occupancy"] else 0,
        )

    @api.private
    def get_state_rooms(self, pms_dashboard_search_param):
        pms_api_check_access(
            user=self.env.user,
            records=self.env["pms.property"]
            .sudo()
            .browse(pms_dashboard_search_param.pmsPropertyId),
        )
        dateFrom = fields.Date.from_string(pms_dashboard_search_param.dateFrom)
        dateTo = fields.Date.from_string(pms_dashboard_search_param.dateTo)
        self.env.cr.execute(
            """
                SELECT 	d.date,
                COALESCE(rln.num_occupied_rooms, 0) num_occupied_rooms,
                COALESCE( rlo.num_out_of_service_rooms, 0) num_out_of_service_rooms,
                COALESCE(total_rooms.num_total_rooms, 0)
                    - COALESCE(rln.num_occupied_rooms, 0)
                    - COALESCE( rlo.num_out_of_service_rooms, 0) free_rooms
                FROM
                (
                    SELECT (CURRENT_DATE + date) date
                    FROM generate_series(date %s - CURRENT_DATE, date %s - CURRENT_DATE
                ) date) d
                LEFT OUTER JOIN (SELECT COUNT(1) num_occupied_rooms, date
                                 FROM pms_reservation_line l
                                 INNER JOIN pms_reservation r ON l.reservation_id = r.id
                                 WHERE l.pms_property_id = %s
                                 AND l.occupies_availability
                                 AND r.reservation_type != 'out'
                                 GROUP BY date
                ) rln ON rln.date = d.date
                LEFT OUTER JOIN (SELECT COUNT(1) num_out_of_service_rooms, date
                                 FROM pms_reservation_line l
                                 INNER JOIN pms_reservation r ON l.reservation_id = r.id
                                 WHERE l.pms_property_id = %s
                                 AND l.occupies_availability
                                 AND r.reservation_type = 'out'
                                 GROUP BY date
                ) rlo ON rlo.date = d.date
                LEFT OUTER JOIN (SELECT COUNT(1) num_total_rooms
                                 FROM pms_room
                                 WHERE pms_property_id = %s
                                 AND active
                ) total_rooms ON true
                GROUP BY d.date, num_occupied_rooms,
                num_out_of_service_rooms, num_total_rooms
                ORDER BY d.date
                    """,
            (
                dateFrom,
                dateTo,
                pms_dashboard_search_param.pmsPropertyId,
                pms_dashboard_search_param.pmsPropertyId,
                pms_dashboard_search_param.pmsPropertyId,
            ),
        )

        result = self.env.cr.dictfetchall()
        state_rooms_result = []
        DashboardStateRooms = PmsDashboardStateRooms
        for item in result:
            state_rooms_result.append(
                DashboardStateRooms(
                    date=datetime.combine(
                        item["date"], datetime.min.time()
                    ).isoformat(),
                    numOccupiedRooms=item["num_occupied_rooms"]
                    if item["num_occupied_rooms"]
                    else 0,
                    numOutOfServiceRooms=item["num_out_of_service_rooms"]
                    if item["num_out_of_service_rooms"]
                    else 0,
                    numFreeRooms=item["free_rooms"] if item["free_rooms"] else 0,
                )
            )
        return state_rooms_result

    @api.private
    def get_reservations_by_sale_channel(self, pms_dashboard_search_param):
        pms_api_check_access(
            user=self.env.user,
            records=self.env["pms.property"]
            .sudo()
            .browse(pms_dashboard_search_param.pmsPropertyId),
        )
        dateFrom = fields.Date.from_string(pms_dashboard_search_param.dateFrom)
        dateTo = fields.Date.from_string(pms_dashboard_search_param.dateTo)
        self.env.cr.execute(
            """
                SELECT CASE WHEN sc.channel_type = 'direct' THEN sc.name
                        ELSE (SELECT name FROM res_partner WHERE id = r.agency_id)
                END AS sale_channel_name,
                CEIL(COUNT(r.id) * 100.00 / tr.num_total_reservations)
                AS percentage_by_sale_channel
                FROM
                (
                    SELECT COUNT(1) num_total_reservations
                    FROM pms_reservation
                    WHERE create_date::date BETWEEN %s AND %s
                    AND reservation_type != 'out'
                    AND pms_property_id = %s
                ) tr,
                pms_reservation r
                INNER JOIN pms_sale_channel sc ON r.sale_channel_origin_id = sc.id
                WHERE r.create_date::date BETWEEN %s AND %s
                AND r.reservation_type != 'out'
                AND r.pms_property_id = %s
                GROUP BY
                    r.sale_channel_origin_id,
                    sc.channel_type, sc.name,
                    r.agency_id,
                    tr.num_total_reservations
                ORDER BY percentage_by_sale_channel DESC;
                """,
            (
                dateFrom,
                dateTo,
                pms_dashboard_search_param.pmsPropertyId,
                dateFrom,
                dateTo,
                pms_dashboard_search_param.pmsPropertyId,
            ),
        )

        result = self.env.cr.dictfetchall()
        state_rooms_result = []
        DashboardReservationsBySaleChannel = PmsDashboardReservationsBySaleChannel
        for item in result:
            state_rooms_result.append(
                DashboardReservationsBySaleChannel(
                    saleChannelName=item["sale_channel_name"]
                    if item["sale_channel_name"]
                    else "",
                    percentageReservationsSoldBySaleChannel=item[
                        "percentage_by_sale_channel"
                    ]
                    if item["percentage_by_sale_channel"]
                    else 0,
                )
            )
        return state_rooms_result

    @api.private
    def get_billing(self, pms_dashboard_search_param):
        pms_api_check_access(
            user=self.env.user,
            records=self.env["pms.property"]
            .sudo()
            .browse(pms_dashboard_search_param.pmsPropertyId),
        )
        date_billing = fields.Date.from_string(pms_dashboard_search_param.date)

        self.env.cr.execute(
            """
            SELECT SUM(l.price_day_total) billing
            FROM pms_reservation_line l
            INNER JOIN pms_reservation r ON l.reservation_id = r.id
            WHERE l.date = %s
            AND l.occupies_availability = true
            AND l.state != 'cancel'
            AND l.pms_property_id = %s
            AND r.reservation_type NOT IN ('out', 'staff')
            """,
            (
                date_billing,
                pms_dashboard_search_param.pmsPropertyId,
            ),
        )

        result = self.env.cr.dictfetchall()
        DashboardNumericResponse = PmsDashboardNumericResponse
        return DashboardNumericResponse(
            value=result[0]["billing"] if result[0]["billing"] else 0,
        )

    @api.private
    def get_adr(self, pms_dashboard_search_param):
        pms_api_check_access(
            user=self.env.user,
            records=self.env["pms.property"]
            .sudo()
            .browse(pms_dashboard_search_param.pmsPropertyId),
        )
        date_from = fields.Date.from_string(pms_dashboard_search_param.dateFrom)
        date_to = fields.Date.from_string(pms_dashboard_search_param.dateTo)

        pms_property = (
            self.env["pms.property"]
            .sudo()
            .browse(pms_dashboard_search_param.pmsPropertyId)
        )
        if not pms_property.exists():
            raise MissingError(_("Property not found"))

        adr = pms_property._get_adr(date_from, date_to)

        DashboardNumericResponse = PmsDashboardNumericResponse

        return DashboardNumericResponse(
            value=adr,
        )

    @api.private
    def get_revpar(self, pms_dashboard_search_param):
        pms_property = (
            self.env["pms.property"]
            .sudo()
            .browse(pms_dashboard_search_param.pmsPropertyId)
        )
        pms_api_check_access(
            user=self.env.user,
            records=pms_property,
        )
        date_from = fields.Date.from_string(pms_dashboard_search_param.dateFrom)
        date_to = fields.Date.from_string(pms_dashboard_search_param.dateTo)

        revpar = pms_property._get_revpar(date_from, date_to)

        DashboardNumericResponse = PmsDashboardNumericResponse

        return DashboardNumericResponse(
            value=revpar,
        )

    @api.private
    def get_number_of_new_folios(self, pms_dashboard_search_param):
        pms_api_check_access(
            user=self.env.user,
            records=self.env["pms.property"]
            .sudo()
            .browse(pms_dashboard_search_param.pmsPropertyId),
        )
        date_new_folios = fields.Date.from_string(pms_dashboard_search_param.date)

        self.env.cr.execute(
            """
             SELECT COUNT(1) new_folios
                FROM pms_folio f
                WHERE DATE(f.create_date) = %s
                AND f.state != 'cancel'
                AND f.pms_property_id = %s
                AND f.reservation_type NOT IN ('out', 'staff')
            """,
            (
                date_new_folios,
                pms_dashboard_search_param.pmsPropertyId,
            ),
        )

        result = self.env.cr.dictfetchall()
        DashboardNumericResponse = PmsDashboardNumericResponse

        return DashboardNumericResponse(
            value=result[0]["new_folios"] if result[0]["new_folios"] else 0,
        )

    @api.private
    def get_overnights(self, pms_dashboard_search_param):
        pms_api_check_access(
            user=self.env.user,
            records=self.env["pms.property"]
            .sudo()
            .browse(pms_dashboard_search_param.pmsPropertyId),
        )
        date = fields.Date.from_string(pms_dashboard_search_param.date)

        self.env.cr.execute(
            """
              SELECT COUNT(1) overnights
                FROM pms_reservation_line l
                INNER JOIN pms_reservation r ON r.id = l.reservation_id
                WHERE l.date = %s
                AND l.state != 'cancel'
                AND l.occupies_availability = true
                AND l.pms_property_id = %s
                AND l.overbooking = false
                AND r.reservation_type != 'out'
            """,
            (
                date,
                pms_dashboard_search_param.pmsPropertyId,
            ),
        )

        result = self.env.cr.dictfetchall()
        DashboardNumericResponse = PmsDashboardNumericResponse

        return DashboardNumericResponse(
            value=result[0]["overnights"] if result[0]["overnights"] else 0,
        )

    @api.private
    def get_cancelled_overnights(self, pms_dashboard_search_param):
        pms_api_check_access(
            user=self.env.user,
            records=self.env["pms.property"]
            .sudo()
            .browse(pms_dashboard_search_param.pmsPropertyId),
        )
        date = fields.Date.from_string(pms_dashboard_search_param.date)

        self.env.cr.execute(
            """
              SELECT COUNT(1) cancelled_overnights
                FROM pms_reservation_line l
                INNER JOIN pms_reservation r ON r.id = l.reservation_id
                WHERE l.date = %s
                AND l.state = 'cancel'
                AND l.occupies_availability = false
                AND l.pms_property_id = %s
                AND l.overbooking = false
                AND r.reservation_type != 'out'
            """,
            (
                date,
                pms_dashboard_search_param.pmsPropertyId,
            ),
        )

        result = self.env.cr.dictfetchall()
        DashboardNumericResponse = PmsDashboardNumericResponse

        return DashboardNumericResponse(
            value=result[0]["cancelled_overnights"]
            if result[0]["cancelled_overnights"]
            else 0,
        )

    @api.private
    def get_overbookings(self, pms_dashboard_search_param):
        pms_api_check_access(
            user=self.env.user,
            records=self.env["pms.property"]
            .sudo()
            .browse(pms_dashboard_search_param.pmsPropertyId),
        )
        date = fields.Date.from_string(pms_dashboard_search_param.date)

        self.env.cr.execute(
            """
              SELECT COUNT(1) overbookings
                FROM pms_reservation_line l
                WHERE l.date = %s
                AND l.pms_property_id = %s
                AND l.overbooking = true
            """,
            (
                date,
                pms_dashboard_search_param.pmsPropertyId,
            ),
        )

        result = self.env.cr.dictfetchall()
        DashboardNumericResponse = PmsDashboardNumericResponse

        return DashboardNumericResponse(
            value=result[0]["overbookings"] if result[0]["overbookings"] else 0,
        )

    @api.private
    def get_occupied_rooms(self, pms_dashboard_search_param):
        pms_api_check_access(
            user=self.env.user,
            records=self.env["pms.property"]
            .sudo()
            .browse(pms_dashboard_search_param.pmsPropertyId),
        )
        dateFrom = fields.Date.from_string(pms_dashboard_search_param.dateFrom)
        dateTo = fields.Date.from_string(pms_dashboard_search_param.dateTo)
        self.env.cr.execute(
            """
            SELECT 	d.date, COALESCE(rln.num_occupied_rooms, 0) AS num_occupied_rooms
            FROM
            (
                SELECT (CURRENT_DATE + date) date
                FROM generate_series(date %s- CURRENT_DATE, date %s - CURRENT_DATE
            ) date) d
            LEFT OUTER JOIN (SELECT COUNT(1) num_occupied_rooms, date
                             FROM pms_reservation_line l
                             INNER JOIN pms_reservation r ON l.reservation_id = r.id
                             WHERE l.pms_property_id = %s
                             AND l.occupies_availability
                             AND r.reservation_type != 'out'
                             GROUP BY date
            ) rln ON rln.date = d.date
            GROUP BY d.date, num_occupied_rooms
            ORDER BY d.date
            """,
            (
                dateFrom,
                dateTo,
                pms_dashboard_search_param.pmsPropertyId,
            ),
        )

        result = self.env.cr.dictfetchall()
        occupied_rooms_result = []
        DashboardStateRooms = PmsDashboardStateRooms
        for item in result:
            occupied_rooms_result.append(
                DashboardStateRooms(
                    date=datetime.combine(
                        item["date"], datetime.min.time()
                    ).isoformat(),
                    numOccupiedRooms=item["num_occupied_rooms"]
                    if item["num_occupied_rooms"]
                    else 0,
                )
            )
        return occupied_rooms_result

    @api.private
    def get_daily_billings(self, pms_dashboard_search_param):
        pms_api_check_access(
            user=self.env.user,
            records=self.env["pms.property"]
            .sudo()
            .browse(pms_dashboard_search_param.pmsPropertyId),
        )
        dateFrom = fields.Date.from_string(pms_dashboard_search_param.dateFrom)
        dateTo = fields.Date.from_string(pms_dashboard_search_param.dateTo)
        self.env.cr.execute(
            """
            SELECT 	d.date, COALESCE(rln.daily_billing, 0) AS daily_billing
            FROM
            (
                SELECT (CURRENT_DATE + date) date
                FROM generate_series(date %s - CURRENT_DATE, date %s - CURRENT_DATE
            ) date) d
            LEFT OUTER JOIN (SELECT sum(l.price_day_total) daily_billing, date
                             FROM pms_reservation_line l
                             INNER JOIN pms_reservation r ON l.reservation_id = r.id
                             WHERE l.pms_property_id = %s
                             AND l.occupies_availability
                             AND r.reservation_type != 'out'
                             GROUP BY date
            ) rln ON rln.date = d.date
            GROUP BY d.date, daily_billing
            ORDER BY d.date;
            """,
            (
                dateFrom,
                dateTo,
                pms_dashboard_search_param.pmsPropertyId,
            ),
        )

        result = self.env.cr.dictfetchall()
        result_daily_billings = []
        DashboardStateRooms = PmsDashboardDailyBilling
        for item in result:
            result_daily_billings.append(
                DashboardStateRooms(
                    date=datetime.combine(
                        item["date"], datetime.min.time()
                    ).isoformat(),
                    billing=item["daily_billing"] if item["daily_billing"] else 0,
                )
            )
        return result_daily_billings

    @api.private
    def get_last_received_folios(self, pms_folio_search_param):
        result_folios = []
        folios = (
            self.env["pms.folio"]
            .sudo()
            .search(
                [
                    ("first_checkin", ">=", datetime.now().date()),
                    ("pms_property_id", "=", pms_folio_search_param.pmsPropertyId),
                    ("reservation_type", "=", "normal"),
                ],
                limit=pms_folio_search_param.limit,
                offset=pms_folio_search_param.offset,
                order="create_date desc",
            )
        )
        pms_property = (
            self.env["pms.property"].sudo().browse(pms_folio_search_param.pmsPropertyId)
        )
        tz_name = pms_property.tz or "UTC"
        local_tz = timezone(tz_name)

        pms_api_check_access(user=self.env.user, records=folios)
        for folio in folios:
            utc_dt = folio.create_date.replace(tzinfo=UTC)
            result_folios.append(
                PmsFolioShortInfo(
                    id=folio.id,
                    name=folio.name,
                    state=folio.state,
                    partnerName=folio.partner_name if folio.partner_name else None,
                    partnerPhone=folio.mobile if folio.mobile else None,
                    partnerEmail=folio.email if folio.email else None,
                    amountTotal=round(folio.amount_total, 2),
                    pendingAmount=round(folio.pending_amount, 2),
                    paymentStateCode=folio.payment_state,
                    paymentStateDescription=dict(
                        folio.fields_get(["payment_state"])["payment_state"][
                            "selection"
                        ]
                    )[folio.payment_state],
                    numReservations=len(folio.reservation_ids),
                    reservationType=folio.reservation_type,
                    closureReasonId=folio.closure_reason_id,
                    agencyId=folio.agency_id.id if folio.agency_id else None,
                    pricelistId=folio.pricelist_id.id if folio.pricelist_id else None,
                    saleChannelId=folio.sale_channel_origin_id.id
                    if folio.sale_channel_origin_id
                    else None,
                    firstCheckin=folio.first_checkin.isoformat(),
                    lastCheckout=folio.last_checkout.isoformat(),
                    createDate=utc_dt.astimezone(local_tz).isoformat(),
                )
            )
        return result_folios

    @api.private
    def get_num_last_received_folios(self, pms_folio_search_param):
        pms_api_check_access(
            user=self.env.user,
            records=self.env["pms.property"]
            .sudo()
            .browse(pms_folio_search_param.pmsPropertyId),
        )
        return (
            self.env["pms.folio"]
            .sudo()
            .search_count(
                [
                    ("first_checkin", ">=", datetime.now().date()),
                    ("pms_property_id", "=", pms_folio_search_param.pmsPropertyId),
                    ("reservation_type", "=", "normal"),
                ],
            )
        )
