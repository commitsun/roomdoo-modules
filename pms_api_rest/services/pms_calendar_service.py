from collections import defaultdict
from datetime import datetime, timedelta

from odoo.addons.base_rest import restapi
from odoo.addons.base_rest_datamodel.restapi import Datamodel
from odoo.addons.component.core import Component
from odoo.addons.pms.models.pms_inventory_rule import LEVEL_GENERAL

from ..pms_api_rest_utils import pms_api_check_access


def build_reservation_line_info(calendar_item, previous_item=False, next_item=False):
    next_itemSplitted = (
        calendar_item["splitted"]
        and next_item
        and calendar_item["date"] < calendar_item["checkout"] - timedelta(days=1)
        and (
            next_item["room_id"] != calendar_item["room_id"]
            or next_item["reservation_id"] != calendar_item["reservation_id"]
        )
    )
    previous_itemSplitted = (
        calendar_item["splitted"]
        and previous_item
        and calendar_item["date"] > calendar_item["checkin"]
        and (
            previous_item["room_id"] != calendar_item["room_id"]
            or previous_item["reservation_id"] != calendar_item["reservation_id"]
        )
    )
    # Warning to invoice to reservation with checkout < today
    # and invoice_state in ('to invoice','to_confirm')
    warning_to_invoice = (
        True
        if (
            calendar_item["checkout"]
            and calendar_item["checkout"] < datetime.today().date()
            and calendar_item["invoice_status"] in ("to_invoice", "to_confirm")
        )
        else None
    )

    # Precheckin status, "completed" if pending_checkin_data == 0
    # "partial" if 0 < pending_checkin_data < adults + children
    # "todo" if pending_checkin_data == adults + children
    precheckin_status = None
    if calendar_item["pending_checkin_data"] is not None:
        if calendar_item["pending_checkin_data"] == 0:
            precheckin_status = "completed"
        elif (
            0
            < calendar_item["pending_checkin_data"]
            < (calendar_item["adults"] or 0) + (calendar_item["children"] or 0)
        ):
            precheckin_status = "partial"
        else:
            precheckin_status = "todo"

    return {
        "date": datetime.combine(
            calendar_item["date"], datetime.min.time()
        ).isoformat(),
        "roomId": calendar_item["room_id"],
        "roomTypeId": calendar_item["room_type_id"],
        "id": calendar_item["id"],
        "state": calendar_item["state"],
        "priceDayTotal": calendar_item["price_day_total"],
        "toAssign": calendar_item["to_assign"],
        "splitted": calendar_item["splitted"],
        "partnerId": calendar_item["partner_id"],
        "partnerName": calendar_item["partner_name"],
        "folioId": calendar_item["folio_id"],
        "reservationId": calendar_item["reservation_id"],
        "reservationName": calendar_item["reservation_name"],
        "reservationType": calendar_item["reservation_type"],
        "checkin": datetime.combine(
            calendar_item["checkin"], datetime.min.time()
        ).isoformat(),
        "checkout": datetime.combine(
            calendar_item["checkout"], datetime.min.time()
        ).isoformat(),
        "priceTotal": calendar_item["price_total"],
        "adults": calendar_item["adults"] or 0,
        "children": calendar_item["children"] or 0,
        "pendingPayment": calendar_item["folio_pending_amount"],
        "closureReasonId": calendar_item["closure_reason_id"],
        "isFirstNight": calendar_item["date"] == calendar_item["checkin"]
        if calendar_item["checkin"]
        else None,
        "isLastNight": calendar_item["date"]
        == calendar_item["checkout"] + timedelta(days=-1)
        if calendar_item["checkout"]
        else None,
        "nextLineSplitted": next_itemSplitted,
        "previousLineSplitted": previous_itemSplitted,
        "isWarningToInvoice": warning_to_invoice,
        "precheckinStatus": precheckin_status,
    }


def build_restriction(item):
    result = {}
    if item["closed"] is not None and item["closed"]:
        result.update({"closed": True})
    if item["closed_arrival"] is not None and item["closed_arrival"]:
        result.update({"closedArrival": True})
    if item["closed_departure"] is not None and item["closed_departure"]:
        result.update({"closedDeparture": True})
    if item["min_stay"] is not None and item["min_stay"] != 0:
        result.update({"minStay": item["min_stay"]})
    if item["max_stay"] is not None and item["max_stay"] != 0:
        result.update({"maxStay": item["max_stay"]})
    if item["min_stay_arrival"] is not None and item["min_stay_arrival"] != 0:
        result.update({"minStayArrival": item["min_stay_arrival"]})
    if item["max_stay_arrival"] is not None and item["max_stay_arrival"] != 0:
        result.update({"maxStayArrival": item["max_stay_arrival"]})
    return result


class PmsCalendarService(Component):
    _inherit = "base.rest.service"
    _name = "pms.private.service"
    _usage = "calendar"
    _collection = "pms.services"

    @restapi.method(
        [
            (
                [
                    "/",
                ],
                "GET",
            )
        ],
        input_param=Datamodel("pms.calendar.search.param"),
        output_param=Datamodel("pms.calendar.render.info", is_list=True),
        auth="jwt_api_pms",
    )
    def get_reservations_calendar(self, calendar_search_param):
        pms_property = (
            self.env["pms.property"].sudo().browse(calendar_search_param.pmsPropertyId)
        )
        pms_api_check_access(user=self.env.user, records=pms_property)
        response = []
        date_from = datetime.strptime(calendar_search_param.dateFrom, "%Y-%m-%d").date()
        date_to = datetime.strptime(calendar_search_param.dateTo, "%Y-%m-%d").date()
        selected_fields_mapper = {
            "date": "dr.date date",
            "room_id": "dr.room_id room_id",
            "capacity": "dr.capacity capacity",
            "room_type_id": "dr.room_type_id room_type_id",
            "room_type_class_id": "dr.room_type_class_id room_type_class_id",
            "id": "l.id id",
            "state": "l.state state",
            "price_day_total": "l.price_day_total price_day_total",
            "to_assign": "r.to_assign to_assign",
            "splitted": "r.splitted splitted",
            "partner_id": "r.partner_id partner_id",
            "partner_name": "r.partner_name partner_name",
            "folio_id": "r.folio_id folio_id",
            "reservation_id": "r.id reservation_id",
            "reservation_name": "r.name reservation_name",
            "reservation_type": "r.reservation_type reservation_type",
            "checkin": "r.checkin checkin",
            "checkout": "r.checkout checkout",
            "price_total": "r.price_total price_total",
            "adults": "r.adults adults",
            "children": "r.children children",
            "folio_pending_amount": "f.pending_amount folio_pending_amount",
            "closure_reason_id": "f.closure_reason_id closure_reason_id",
            "closed": "ru.closed closed",
            "closed_departure": "ru.closed_departure closed_departure",
            "closed_arrival": "ru.closed_arrival closed_arrival",
            "min_stay": "ru.min_stay min_stay",
            "min_stay_arrival": "ru.min_stay_arrival min_stay_arrival",
            "max_stay": "ru.max_stay max_stay",
            "max_stay_arrival": "ru.max_stay_arrival max_stay_arrival",
            "invoice_status": "f.invoice_status invoice_status",
            "pending_checkin_data": "r.pending_checkin_data pending_checkin_data",
        }
        selected_fields_sql = list(selected_fields_mapper.values())
        sql_select = "SELECT %s" % ", ".join(selected_fields_sql)
        self.env.cr.execute(
            f"""
                {sql_select}
                FROM
                    (SELECT dates.date,
                            r_rt_rtc.room_id,
                            r_rt_rtc.capacity,
                            r_rt_rtc.room_type_id,
                            r_rt_rtc.room_type_class_id,
                            r_rt_rtc.sequence
                     FROM (SELECT (CURRENT_DATE + date ) date
                        FROM generate_series(date %s- CURRENT_DATE,
                                             date %s - CURRENT_DATE) date
                     ) dates,
                    (SELECT r.id room_id, r.capacity, rt.id room_type_id,
                        rtc.id room_type_class_id, r.sequence
                    FROM pms_room r
                    INNER JOIN pms_room_type rt ON rt.id = r.room_type_id
                    INNER JOIN pms_room_type_class rtc ON rtc.id = rt.class_id
                    WHERE r.active = true AND r.pms_property_id = %s) r_rt_rtc
                    ) dr
                    LEFT OUTER JOIN (
                                SELECT l.id, l.state, l.price_day_total,
                                l.room_id, l.date, l.reservation_id
                                FROM pms_reservation_line l
                                INNER JOIN pms_reservation r ON r.id = l.reservation_id
                                WHERE l.pms_property_id = %s AND l.state != 'cancel'
                                AND l.occupies_availability = true AND l.date <= %s
                                AND l.reservation_id = r.id
                                AND r.overbooking = false
                    ) l ON l.room_id = dr.room_id AND l.date = dr.date
                    -- The restrictions are stored by date range. Overlapping
                    -- ranges are legal and the one written last wins the
                    -- nights they share, which is what the ORDER BY picks.
                    LEFT JOIN LATERAL (
                        SELECT rule.min_stay, rule.min_stay_arrival,
                               rule.max_stay, rule.max_stay_arrival,
                               rule.closed, rule.closed_departure,
                               rule.closed_arrival
                        FROM pms_availability_plan_rule rule
                        WHERE rule.availability_plan_id = %s
                            AND rule.pms_property_id = %s
                            AND rule.room_type_id = dr.room_type_id
                            AND dr.date BETWEEN rule.date_from AND rule.date_to
                        ORDER BY rule.write_date DESC, rule.id DESC
                        LIMIT 1
                    ) ru ON TRUE
                    LEFT OUTER JOIN pms_reservation r ON l.reservation_id = r.id
                    LEFT OUTER JOIN pms_folio f ON r.folio_id = f.id
                    ORDER BY dr.sequence, dr.room_id, dr.date
                    """,
            (
                calendar_search_param.dateFrom,
                calendar_search_param.dateTo,
                calendar_search_param.pmsPropertyId,
                calendar_search_param.pmsPropertyId,
                calendar_search_param.dateTo,
                calendar_search_param.availabilityPlanId,
                calendar_search_param.pmsPropertyId,
            ),
        )
        result = self.env.cr.dictfetchall()
        CalendarRenderInfo = self.env.datamodels["pms.calendar.render.info"]
        last_room_id = False
        last_reservation_id = False
        index_date_last_reservation = False
        for index, item in enumerate(result):
            date = {
                "date": datetime.combine(item["date"], datetime.min.time()).isoformat(),
                "reservationLines": [],
            }
            restriction = build_restriction(item)
            if restriction:
                date.update(
                    {
                        "restriction": restriction,
                    }
                )

            if last_room_id != item["room_id"]:
                last_room_id = item["room_id"]
                last_reservation_id = False
                response.append(
                    CalendarRenderInfo(
                        roomId=item["room_id"],
                        capacity=item["capacity"],
                        roomTypeClassId=item["room_type_class_id"],
                        roomTypeId=item["room_type_id"],
                        dates=[date],
                    )
                )
            else:
                response[-1].dates.append(date)
            if (
                item["reservation_id"] is not None
                and item["reservation_id"] != last_reservation_id
            ):
                response[-1].dates[-1]["reservationLines"].append(
                    build_reservation_line_info(
                        item,
                        previous_item=False
                        if (not item["splitted"] or item["date"] == date_from)
                        else result[index - 1],
                        next_item=False
                        if (not item["splitted"] or item["date"] == date_to)
                        else result[index + 1],
                    )
                )
                last_reservation_id = item["reservation_id"]
                index_date_last_reservation = len(response[-1].dates) - 1
            elif (
                item["reservation_id"] is not None
                and item["reservation_id"] == last_reservation_id
            ):
                response[-1].dates[index_date_last_reservation][
                    "reservationLines"
                ].append(
                    build_reservation_line_info(
                        item,
                        previous_item=False
                        if (not item["splitted"] or item["date"] == date_from)
                        else result[index - 1],
                        next_item=False
                        if (not item["splitted"] or item["date"] == date_to)
                        else result[index + 1],
                    )
                )
                last_reservation_id = item["reservation_id"]
            else:
                last_reservation_id = False
        return response

    @restapi.method(
        [
            (
                [
                    "/calendar-prices-rules",
                ],
                "GET",
            )
        ],
        input_param=Datamodel("pms.calendar.search.param"),
        output_param=Datamodel("pms.calendar.prices.rules.render.info", is_list=True),
        auth="jwt_api_pms",
    )
    def get_prices_rules_calendar(self, calendar_search_param):
        """Prices and availability rules of the room types of the property.

        One entry per room type with rooms in the property, with one dict per
        date. Besides the price, the item of the pricelist that sets it
        (pricelistItemId) and the availability rules, each date tells:

        - priceDerived: the price is derived from the one of another room
          type, as the pricelist has no rule of its own for this one that
          day. It is the price the pricing engine sells and it changes with
          the price of that room type. Setting a price on that date creates
          an item of the room type, which overrides the derivation.
        - priceBaseRoomTypeId: the room type the price is derived from in the
          pricelist, also on the dates with an item of the room type
          (overrides), or null when the room type does not derive its price
          in the pricelist.
        """
        pms_property = (
            self.env["pms.property"].sudo().browse(calendar_search_param.pmsPropertyId)
        )
        pms_api_check_access(user=self.env.user, records=pms_property)
        response = []
        date_from = datetime.strptime(calendar_search_param.dateFrom, "%Y-%m-%d").date()
        date_to = datetime.strptime(calendar_search_param.dateTo, "%Y-%m-%d").date()

        self.env.cr.execute(
            """
                SELECT dr.room_type_id,
                dr.date date,
                it.id pricelist_item_id,
                av.id availability_plan_rule_id,
                COALESCE(plan_inv.max_avail, inv.max_avail, dr.default_max_avail)
                    max_avail,
                COALESCE(plan_inv.quota, inv.quota, dr.default_quota) quota,
                COALESCE(av.closed, FALSE) closed,
                COALESCE(av.closed_arrival, FALSE) closed_arrival,
                COALESCE(av.closed_Departure, FALSE) closed_departure,
                COALESCE(av.min_stay, 0) min_stay,
                COALESCE(av.min_stay_arrival, 0) min_stay_arrival,
                COALESCE(av.max_stay, 0) max_stay,
                COALESCE(av.max_stay_arrival, 0) max_stay_arrival,
                COALESCE(
                    it.fixed_price,
                    (
                        SELECT pt.list_price
                        FROM product_template pt
                        WHERE pt.id = pp.product_tmpl_id
                    )
                ) AS price,
                (SELECT COUNT (1)
                    FROM pms_room r
                    WHERE r.room_type_id = dr.room_type_id
                        AND r.active = true AND r.pms_property_id = %s
                    AND NOT EXISTS (SELECT 1
                                    FROM pms_reservation_line
                                    WHERE date = dr.date
                                    AND occupies_availability = true
                                    AND room_id = r.id
                                    AND r.is_shared_room = false)
                 ) free_rooms
                FROM
                (
                    SELECT  dates.date, rt_r.room_type_id, rt_r.sequence,
                            rt_r.product_id, rt_r.default_max_avail, rt_r.default_quota
                    FROM
                    (
                        SELECT (CURRENT_DATE + date) date
                        FROM generate_series(date %s- CURRENT_DATE,
                                             date %s - CURRENT_DATE) date
                    ) dates,
                    (
                        SELECT  rt.id room_type_id,
                                rt.sequence,
                                rt.product_id,
                                rt.default_max_avail,
                                rt.default_quota
                        FROM pms_room_type rt
                        WHERE EXISTS (  SELECT 1
                                        FROM pms_room
                                        WHERE pms_property_id = %s
                                        AND room_type_id = rt.id
                                        AND active = true)
                    ) rt_r
                ) dr
                INNER JOIN product_product pp ON pp.id = dr.product_id
                -- Same reading as the inventory below: the restrictions are
                -- ranges, and the rule written last wins the overlap.
                LEFT JOIN LATERAL (
                    SELECT rule.id, rule.min_stay, rule.min_stay_arrival,
                           rule.max_stay, rule.max_stay_arrival, rule.closed,
                           rule.closed_departure, rule.closed_arrival
                    FROM pms_availability_plan_rule rule
                    WHERE rule.pms_property_id = %s
                        AND rule.availability_plan_id = %s
                        AND rule.room_type_id = dr.room_type_id
                        AND dr.date BETWEEN rule.date_from AND rule.date_to
                    ORDER BY rule.write_date DESC, rule.id DESC
                    LIMIT 1
                ) av ON TRUE
                -- The commercial inventory left the plan rules. This mirrors
                -- what pms.inventory.rule resolves at the general scope: the
                -- rule written last wins the overlap, and with no rule at all
                -- the room type defaults apply (the COALESCE above). The
                -- declared value is what the calendar edits, so the quota is
                -- NOT reduced here by what the scope already sold.
                LEFT JOIN LATERAL (
                    SELECT ir.quota, ir.max_avail
                    FROM pms_inventory_rule ir
                    WHERE ir.pms_property_id = %s
                        AND ir.room_type_id = dr.room_type_id
                        AND ir.sale_channel_id IS NULL
                        AND ir.agency_id IS NULL
                        AND ir.active
                        AND dr.date BETWEEN ir.date_from AND ir.date_to
                    ORDER BY ir.write_date DESC, ir.id DESC
                    LIMIT 1
                ) inv ON TRUE
                -- A property whose revenue team works per plan keeps the quota
                -- and the maximum of every plan (pms.availability.plan.inventory,
                -- temporary): those of the plan asked for win, as the plan
                -- rules did. The other properties have no rows there.
                LEFT JOIN LATERAL (
                    SELECT pinv.quota, pinv.max_avail
                    FROM pms_availability_plan_inventory pinv
                    WHERE pinv.pms_property_id = %s
                        AND pinv.availability_plan_id = %s
                        AND pinv.room_type_id = dr.room_type_id
                        AND pinv.date = dr.date
                    LIMIT 1
                ) plan_inv ON TRUE
                LEFT OUTER JOIN product_pricelist_item it
                    ON it.date_start_consumption = dr.date
                    AND it.date_end_consumption = dr.date
                    AND it.product_id = dr.product_id
                    AND it.active = true
                    AND it.pricelist_id = %s
                AND EXISTS (SELECT 1
                            FROM product_pricelist_item_pms_property_rel relp
                            WHERE relp.product_pricelist_item_id = it.id
                                AND relp.pms_property_id = %s)
                ORDER BY dr.sequence, dr.room_type_id, dr.date;
            """,
            (
                calendar_search_param.pmsPropertyId,
                date_from,
                date_to,
                calendar_search_param.pmsPropertyId,
                calendar_search_param.pmsPropertyId,
                calendar_search_param.availabilityPlanId,
                calendar_search_param.pmsPropertyId,
                calendar_search_param.pmsPropertyId,
                calendar_search_param.availabilityPlanId,
                calendar_search_param.pricelistId,
                calendar_search_param.pmsPropertyId,
            ),
        )

        result = self.env.cr.dictfetchall()
        self._apply_derived_room_type_prices(
            result, calendar_search_param.pricelistId, pms_property.id
        )
        self._apply_rooms_on_sale(
            result,
            pms_property.id,
            date_from,
            date_to,
            calendar_search_param.availabilityPlanId,
        )
        CalendarPricesRulesRenderInfo = self.env.datamodels[
            "pms.calendar.prices.rules.render.info"
        ]
        last_room_type_id = False
        for _index, item in enumerate(result):
            date = {
                "date": datetime.combine(item["date"], datetime.min.time()).isoformat(),
                "freeRooms": item["free_rooms"],
                "pricelistItemId": item["pricelist_item_id"],
                "price": item["price"],
                "priceDerived": item["price_derived"],
                "priceBaseRoomTypeId": item["price_base_room_type_id"],
                "roomsOnSale": item["rooms_on_sale"],
                "quotaSold": item["quota_sold"],
                #
                "availabilityPlanRuleId": item["availability_plan_rule_id"],
                "maxAvail": item["max_avail"],
                "quota": item["quota"],
                "closed": item["closed"],
                "closedArrival": item["closed_arrival"],
                "closedDeparture": item["closed_departure"],
                "minStay": item["min_stay"],
                "minStayArrival": item["min_stay_arrival"],
                "maxStay": item["max_stay"],
                "maxStayArrival": item["max_stay_arrival"],
            }
            if last_room_type_id != item["room_type_id"]:
                last_room_type_id = item["room_type_id"]
                response.append(
                    CalendarPricesRulesRenderInfo(
                        roomTypeId=item["room_type_id"],
                        dates=[date],
                    )
                )
            else:
                response[-1].dates.append(date)
        return response

    def _apply_rooms_on_sale(
        self, rows, pms_property_id, date_from, date_to, availability_plan_id=None
    ):
        """Tell every row how many rooms the inventory lets sell that night.

        ``rooms_on_sale`` is the lowest of the free rooms, the maximum and
        what is left of the quota, as ``pms.inventory.rule`` resolves them
        for the general scope (the quota is a total to sell: every room night
        sold uses it, cancelled ones included). Closing restrictions of the
        plan (closed, arrival, stays) are not applied: the planning tells
        them apart. ``quota_sold`` is what the general quota has used, for
        the planning to preview an unsaved quota. Both are None when the
        installed pms has no inventory rules.

        A property that keeps its inventory per availability plan
        (``pms.availability.plan.inventory``, temporary) has no inventory
        rules: on the nights the plan asked for has a row, that row decides,
        as it does for the sale. Its quota is already what is left to sell,
        so nothing has used it here (``quota_sold`` 0). Read from the rules
        alone, those nights showed the defaults of the room type, often a
        maximum of 0, as sold out.
        """
        Rule = self.env.get("pms.inventory.rule")
        if Rule is None:
            for row in rows:
                row["rooms_on_sale"] = None
                row["quota_sold"] = None
            return
        Rule = Rule.sudo()
        caps = Rule.get_inventory_caps(pms_property_id, date_from, date_to)
        consumption = Rule._get_quota_consumption(pms_property_id, date_from, date_to)
        plan_caps = {}
        PlanInventory = self.env.get("pms.availability.plan.inventory")
        if PlanInventory is not None and availability_plan_id:
            plan_caps = PlanInventory.sudo()._get_caps(
                availability_plan_id, pms_property_id, date_from, date_to
            )
        for row in rows:
            key = (row["room_type_id"], row["date"])
            if key in plan_caps:
                cap = plan_caps[key]
                quota_sold = 0
            else:
                cap = caps.get(key)
                quota_sold = consumption.get((LEVEL_GENERAL, *key), 0)
            free_rooms = max(row["free_rooms"], 0)
            row["rooms_on_sale"] = free_rooms if cap is None else min(free_rooms, cap)
            row["quota_sold"] = quota_sold

    def _apply_derived_room_type_prices(self, rows, pricelist_id, pms_property_id):
        """Price the rows of the room types deriving their price as sold.

        The query of the grid reads the daily items of the pricelist and, on
        the days a room type has none, its list price. A room type deriving
        its price from another one has no items on the days it follows that
        room type: the pricing engine derives its price when the pricelist
        has no rule for it. Those rows get the price the engine sells instead,
        computed for all the room types of a date at once. A row with an item
        of the room type is an override and keeps its price.

        Updates ``rows``, the rows of the query, adding to every one:

        - ``price_derived``: the price is derived, as the pricelist has no
          rule for the room type that day
        - ``price_base_room_type_id``: the room type the price is derived
          from in the pricelist, None when it is not derived there (null, as
          ``pricelist_item_id`` with no item and in the room type info)
        """
        for row in rows:
            row["price_derived"] = False
            row["price_base_room_type_id"] = None
        # As superuser, like the query: the access to the property is checked
        pricelist = self.env["product.pricelist"].sudo().browse(pricelist_id).exists()
        room_types = self.env["pms.room.type"].sudo()
        # Nothing is derived while the pms module installed does not derive
        # room type prices yet
        if (
            not rows
            or not pricelist
            or "price_base_room_type_id" not in room_types._fields
        ):
            return
        room_types = room_types.browse(
            sorted({row["room_type_id"] for row in rows})
        )._get_price_derivation(pricelist)
        base_room_type_ids = {
            room_type.id: room_type.price_base_room_type_id.id
            for room_type in room_types
        }
        product_ids = {
            room_type.id: room_type.product_id.id for room_type in room_types
        }
        rows_by_date = defaultdict(list)
        for row in rows:
            if row["room_type_id"] not in base_room_type_ids:
                continue
            row["price_base_room_type_id"] = base_room_type_ids[row["room_type_id"]]
            # An item of the room type that day overrides the derivation
            if not row["pricelist_item_id"]:
                rows_by_date[row["date"]].append(row)
        for date, date_rows in rows_by_date.items():
            products = room_types.product_id.browse(
                sorted({product_ids[row["room_type_id"]] for row in date_rows})
            )
            prices = pricelist._compute_price_rule(
                products, 1, consumption_date=date, pms_property_id=pms_property_id
            )
            for row in date_rows:
                price, rule_id = prices[product_ids[row["room_type_id"]]]
                row["price"] = pricelist.currency_id.round(price)
                # Any rule of the pricelist covering the room type that day,
                # such as a category or a global one, wins over the derivation
                row["price_derived"] = not rule_id

    @restapi.method(
        [
            (
                [
                    "/calendar-headers",
                ],
                "GET",
            )
        ],
        input_param=Datamodel("pms.calendar.header.search.param"),
        output_param=Datamodel("pms.calendar.header.info", is_list=True),
        auth="jwt_api_pms",
    )
    def get_calendar_headers(self, calendar_search_param):
        pms_property = (
            self.env["pms.property"].sudo().browse(calendar_search_param.pmsPropertyId)
        )
        pms_api_check_access(user=self.env.user, records=pms_property)
        response = []
        date_from = datetime.strptime(calendar_search_param.dateFrom, "%Y-%m-%d").date()
        date_to = datetime.strptime(calendar_search_param.dateTo, "%Y-%m-%d").date()

        room_ids = tuple(calendar_search_param.roomIds)

        self.env.cr.execute(
            """
            SELECT d.date,
            bool_or(l.overbooking) overbooking,
            CEIL(SUM(l.price_day_total)) daily_billing,
            tr.num_total_rooms
            -
            (
                SELECT COUNT(1)
                FROM pms_reservation_line l
                INNER JOIN pms_reservation r  ON r.id = l.reservation_id
                WHERE l.date = d.date
                AND l.pms_property_id = %s
                AND l.state != 'cancel'
                AND l.occupies_availability = true
                AND l.room_id IN %s
                AND r.overbooking = false
            ) free_rooms,
            CEIL((
                SELECT COUNT(1)
                FROM pms_reservation_line l
                INNER JOIN pms_reservation r  ON r.id = l.reservation_id
                WHERE r.reservation_type NOT IN ('out', 'staff')
                AND r.pms_property_id = %s
                AND l.occupies_availability = true
                AND l.state != 'cancel'
                AND l.room_id IN %s
                AND l.date = d.date
                AND r.overbooking = false
            ) * 100.00 / tr.num_total_rooms) occupancy_rate
            FROM (
                    SELECT (CURRENT_DATE + date) date
                    FROM generate_series(date %s- CURRENT_DATE, date %s - CURRENT_DATE
            ) date) d
            LEFT OUTER JOIN (	SELECT date, price_day_total, overbooking
                                FROM pms_reservation_line
                                WHERE pms_property_id = %s
                                AND room_id IN %s
            ) l ON l.date = d.date,
            (	SELECT COUNT(1) num_total_rooms
                FROM pms_room
                WHERE pms_property_id = %s
                AND id IN %s
            ) tr
            GROUP BY d.date, tr.num_total_rooms
            ORDER BY d.date;
            """,
            (
                calendar_search_param.pmsPropertyId,
                room_ids,
                calendar_search_param.pmsPropertyId,
                room_ids,
                date_from,
                date_to,
                calendar_search_param.pmsPropertyId,
                room_ids,
                calendar_search_param.pmsPropertyId,
                room_ids,
            ),
        )

        result = self.env.cr.dictfetchall()
        CalendarHeaderInfo = self.env.datamodels["pms.calendar.header.info"]

        for item in result:
            response.append(
                CalendarHeaderInfo(
                    date=datetime.combine(
                        item["date"], datetime.min.time()
                    ).isoformat(),
                    dailyBilling=item["daily_billing"] if item["daily_billing"] else 0,
                    freeRooms=item["free_rooms"] if item["free_rooms"] else 0,
                    occupancyRate=item["occupancy_rate"]
                    if item["occupancy_rate"]
                    else 0,
                    overbooking=item["overbooking"] if item["overbooking"] else False,
                )
            )

        return response

    @restapi.method(
        [
            (
                [
                    "/swap",
                ],
                "POST",
            )
        ],
        input_param=Datamodel("pms.calendar.swap.info", is_list=False),
        auth="jwt_api_pms",
    )
    def swap_reservation_slices(self, swap_info):
        reservation_lines_target = (
            self.env["pms.reservation.line"]
            .sudo()
            .search([("id", "in", swap_info.reservationLineIds)])
            .sorted(key=lambda line: line.date)
        )
        pms_api_check_access(user=self.env.user, records=reservation_lines_target)
        for reservation_line in reservation_lines_target:
            old_room_id = reservation_line.room_id
            affected_line = (
                self.env["pms.reservation.line"]
                .sudo()
                .search(
                    [
                        ("date", "=", reservation_line.date),
                        ("room_id", "=", swap_info.roomId),
                    ]
                )
            )
            reservation_line.with_context(
                avoid_availability_check=True
            ).room_id = swap_info.roomId
            affected_line.with_context(
                avoid_availability_check=True
            ).room_id = old_room_id

    @restapi.method(
        [
            (
                [
                    "/daily-invoicing",
                ],
                "GET",
            )
        ],
        input_param=Datamodel("pms.calendar.search.param", is_list=False),
        output_param=Datamodel("pms.calendar.daily.invoicing", is_list=True),
        auth="jwt_api_pms",
    )
    def get_daily_invoincing(self, pms_calendar_search_param):
        pms_property_id = pms_calendar_search_param.pmsPropertyId
        pms_api_check_access(
            user=self.env.user,
            records=self.env["pms.property"].sudo().browse(pms_property_id),
        )
        date_from = datetime.strptime(
            pms_calendar_search_param.dateFrom, "%Y-%m-%d"
        ).date()
        date_to = datetime.strptime(pms_calendar_search_param.dateTo, "%Y-%m-%d").date()
        count_nights = (date_to - date_from).days + 1
        target_dates = [date_from + timedelta(days=x) for x in range(count_nights)]

        self.env.cr.execute(
            """
            SELECT night.date, SUM(night.price_day_total) AS production
            FROM    pms_reservation_line  night
            WHERE   (night.pms_property_id = %s)
                AND (night.date in %s)
            GROUP BY night.date
            """,
            (
                pms_property_id,
                tuple(target_dates),
            ),
        )
        production_per_nights_date = self.env.cr.fetchall()

        self.env.cr.execute(
            """
            SELECT service.date, SUM(service.price_day_total) AS production
            FROM    pms_service_line service
            WHERE   (service.pms_property_id = %s)
                AND (service.date in %s)
            GROUP BY service.date
            """,
            (
                pms_property_id,
                tuple(target_dates),
            ),
        )
        production_per_services_date = self.env.cr.fetchall()

        production_per_nights_dict = [
            {"date": item[0], "total": item[1]} for item in production_per_nights_date
        ]
        production_per_services_dict = [
            {"date": item[0], "total": item[1]} for item in production_per_services_date
        ]

        result = []
        PmsCalendarDailyInvoicing = self.env.datamodels["pms.calendar.daily.invoicing"]
        for day in target_dates:
            night_production = next(
                (
                    item["total"]
                    for item in production_per_nights_dict
                    if item["date"] == day
                ),
                False,
            )
            service_production = next(
                (
                    item["total"]
                    for item in production_per_services_dict
                    if item["date"] == day
                ),
                False,
            )
            result.append(
                PmsCalendarDailyInvoicing(
                    date=datetime.combine(day, datetime.min.time()).isoformat(),
                    invoicingTotal=round(
                        (night_production or 0) + (service_production or 0), 2
                    ),
                )
            )

        return result

    @restapi.method(
        [
            (
                [
                    "/free-rooms",
                ],
                "GET",
            )
        ],
        input_param=Datamodel("pms.calendar.search.param", is_list=False),
        output_param=Datamodel("pms.calendar.free.daily.rooms.by.type", is_list=True),
        auth="jwt_api_pms",
    )
    def get_free_rooms(self, pms_calendar_search_param):
        pms_property_id = pms_calendar_search_param.pmsPropertyId
        pms_api_check_access(
            user=self.env.user,
            records=self.env["pms.property"].sudo().browse(pms_property_id),
        )
        date_from = datetime.strptime(
            pms_calendar_search_param.dateFrom, "%Y-%m-%d"
        ).date()
        date_to = datetime.strptime(pms_calendar_search_param.dateTo, "%Y-%m-%d").date()
        count_nights = (date_to - date_from).days + 1
        target_dates = [date_from + timedelta(days=x) for x in range(count_nights)]

        self.env.cr.execute(
            """
            SELECT  night.date AS date, room.room_type_id AS room_type,
                    COUNT(night.id) AS count
            FROM    pms_reservation_line  night
                    LEFT JOIN pms_room room
                        ON night.room_id = room.id
            WHERE   (night.pms_property_id = %s)
                AND (night.date in %s)
                AND (night.occupies_availability = True)
            GROUP BY night.date, room.room_type_id
            """,
            (
                pms_property_id,
                tuple(target_dates),
            ),
        )
        result_sql = self.env.cr.fetchall()
        rooms = (
            self.env["pms.room"]
            .sudo()
            .search([("pms_property_id", "=", pms_property_id)])
        )
        room_types = rooms.mapped("room_type_id")
        total_rooms_by_room_type = [
            {
                "room_type_id": room_type.id,
                "rooms_total": len(
                    self.env["pms.room"]
                    .with_context(active_test=True)
                    .sudo()
                    .search(
                        [
                            ("room_type_id", "=", room_type.id),
                            ("pms_property_id", "=", pms_property_id),
                        ]
                    )
                ),
            }
            for room_type in room_types
        ]
        PmsCalendarFreeDailyRoomsByType = self.env.datamodels[
            "pms.calendar.free.daily.rooms.by.type"
        ]
        result = []
        for day in target_dates:
            for total_room_type in total_rooms_by_room_type:
                count_occupied_night_by_room_type = next(
                    (
                        item[2]
                        for item in result_sql
                        if item[0] == day and item[1] == total_room_type["room_type_id"]
                    ),
                    0,
                )
                result.append(
                    PmsCalendarFreeDailyRoomsByType(
                        date=str(
                            datetime.combine(day, datetime.min.time()).isoformat()
                        ),
                        roomTypeId=total_room_type["room_type_id"],
                        freeRooms=total_room_type["rooms_total"]
                        - count_occupied_night_by_room_type,
                    )
                )
        return result

    @restapi.method(
        [
            (
                [
                    "/alerts-per-day",
                ],
                "GET",
            )
        ],
        input_param=Datamodel("pms.calendar.search.param", is_list=False),
        output_param=Datamodel("pms.calendar.alerts.per.day", is_list=True),
        auth="jwt_api_pms",
    )
    def get_alerts_per_day(self, pms_calendar_search_param):
        pms_property_id = pms_calendar_search_param.pmsPropertyId
        pms_api_check_access(
            user=self.env.user,
            records=self.env["pms.property"].sudo().browse(pms_property_id),
        )
        date_from = datetime.strptime(
            pms_calendar_search_param.dateFrom, "%Y-%m-%d"
        ).date()
        date_to = datetime.strptime(pms_calendar_search_param.dateTo, "%Y-%m-%d").date()
        count_nights = (date_to - date_from).days + 1
        target_dates = [date_from + timedelta(days=x) for x in range(count_nights)]
        self.env.cr.execute(
            """
            SELECT  night.date AS date, COUNT(night.id) AS count
            FROM    pms_reservation_line  night
            WHERE   (night.pms_property_id = %s)
                AND (night.date in %s)
                AND (night.overbooking = True)
            GROUP BY night.date
            """,
            (
                pms_property_id,
                tuple(target_dates),
            ),
        )
        result_sql = self.env.cr.fetchall()
        PmsCalendarAlertsPerDay = self.env.datamodels["pms.calendar.alerts.per.day"]
        result = []
        for day in target_dates:
            overbooking_lines = next(
                (item[1] for item in result_sql if item[0] == day), 0
            )
            result.append(
                PmsCalendarAlertsPerDay(
                    date=str(datetime.combine(day, datetime.min.time()).isoformat()),
                    overbooking=True if overbooking_lines > 0 else False,
                )
            )
        return result

    @restapi.method(
        [
            (
                [
                    "/p/<int:reservation_id>",
                ],
                "PATCH",
            )
        ],
        input_param=Datamodel("pms.reservation.updates", is_list=False),
        auth="jwt_api_pms",
    )
    def update_reservation(self, reservation_id, reservation_lines_changes):
        if reservation_lines_changes.reservationLinesChanges:
            # TEMP: Disabled temporal date changes to avoid drag&drops errors
            lines_to_change = (
                self.env["pms.reservation.line"]
                .sudo()
                .browse(
                    [
                        item["reservationLineId"]
                        for item in reservation_lines_changes.reservationLinesChanges
                    ]
                )
            )
            pms_api_check_access(user=self.env.user, records=lines_to_change)
            lines_to_change.room_id = reservation_lines_changes.reservationLinesChanges[
                0
            ]["roomId"]
        else:
            reservation_to_update = (
                self.env["pms.reservation"].sudo().search([("id", "=", reservation_id)])
            )
            pms_api_check_access(user=self.env.user, records=reservation_to_update)
            reservation_vals = {}

            if reservation_lines_changes.preferredRoomId:
                reservation_vals.update(
                    {"preferred_room_id": reservation_lines_changes.preferredRoomId}
                )
            if reservation_lines_changes.boardServiceId is not None:
                reservation_vals.update(
                    {"board_service_id": reservation_lines_changes.boardServiceId}
                )
            if reservation_lines_changes.pricelistId:
                reservation_vals.update(
                    {"pricelist_id": reservation_lines_changes.pricelistId}
                )
            if reservation_lines_changes.adults:
                reservation_vals.update({"adults": reservation_lines_changes.adults})
            if reservation_lines_changes.children is not None:
                reservation_vals.update(
                    {"children": reservation_lines_changes.children}
                )
            if reservation_lines_changes.segmentationId:
                reservation_vals.update(
                    {
                        "segmentation_ids": [
                            (6, 0, [reservation_lines_changes.segmentationId])
                        ]
                    }
                )
            reservation_to_update.write(reservation_vals)
