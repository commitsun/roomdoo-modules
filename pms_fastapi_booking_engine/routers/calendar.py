# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import itertools
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Annotated

from fastapi import Query, Response
from fastapi.responses import JSONResponse

from odoo import _, models
from odoo.tools.float_utils import json_float_round

from odoo.addons.pms_fastapi.dependencies import PublicEnv
from odoo.addons.pms_fastapi_booking_engine.models.fastapi_endpoint import (
    booking_engine_router,
)
from odoo.addons.pms_fastapi_booking_engine.routers.availability import (
    MAX_DAYS_AHEAD,
    AvailabilitySearch,
    OfferOption,
    RoomTypeOption,
)
from odoo.addons.pms_fastapi_booking_engine.schemas.availability import Problem
from odoo.addons.pms_fastapi_booking_engine.schemas.calendar import (
    CalendarNight,
    CalendarResponse,
)

# Three months of the date picker: it asks again when the guest scrolls further.
MAX_CALENDAR_NIGHTS = 93
# Nights by room types by rates by rooms a calendar prices at once: three
# months of up to 64 combinations of room type and rate for one room.
CALENDAR_MAX_EVALUATIONS_PARAM = "pms_fastapi_booking_engine.calendar_max_evaluations"
DEFAULT_CALENDAR_MAX_EVALUATIONS = 6000


@booking_engine_router.get(
    "/properties/{propertyId}/calendar",
    response_model=CalendarResponse,
    responses={
        400: {
            "model": Problem,
            "description": "Window or party not valid, or a window longer than "
            "the property can be priced for at once (application/problem+json).",
        },
        404: {
            "model": Problem,
            "description": "Unknown property, or not bookable online "
            "(application/problem+json).",
        },
        "default": {"description": "Other errors."},
    },
)
async def get_calendar(
    env: PublicEnv,
    response: Response,
    propertyId: int,
    date_from: Annotated[
        date, Query(alias="from", description="First night (YYYY-MM-DD).")
    ],
    to: Annotated[
        date,
        Query(
            description="End of the window (YYYY-MM-DD). Exclusive, like a "
            "check-out."
        ),
    ],
    adults: Annotated[int, Query(description="Adults of the whole booking.")],
    children: Annotated[int, Query(description="Children of the whole booking.")],
    rooms: Annotated[int, Query(description="Rooms wanted.")],
) -> CalendarResponse:
    """Night by night, whether the party can be lodged, the cheapest price of the
    night, the minimum stay and whether arrival is closed, for the date picker.
    Public: it needs no token."""
    helper = env["pms_booking_engine.calendar_router.helper"].new()
    result = helper.get_calendar(propertyId, date_from, to, adults, children, rooms)
    if not isinstance(result, JSONResponse):
        response.headers["Cache-Control"] = helper._get_availability_cache_control()
    return result


@dataclass(eq=False)
class CalendarWindow(AvailabilitySearch):
    """The nights of the date picker, and what is resolved once for all of
    them."""

    # By availability plan id: the rule and the inventory cap (None for no cap)
    # that decide each (room type id, night)
    rules: dict = field(default_factory=dict)
    caps: dict = field(default_factory=dict)
    # By availability plan id: the board services it closes each night
    closed_boards: dict = field(default_factory=dict)
    # The board services offered, sorted, by (pricelist id, ids of the board
    # services available): the same for most nights
    offer_boards: dict = field(default_factory=dict)
    # Rooms free each (room type id, night)
    real_avail: dict = field(default_factory=dict)
    capacities: dict = field(default_factory=dict)


class PmsBookingEngineCalendarRouterHelper(models.AbstractModel):
    _name = "pms_booking_engine.calendar_router.helper"
    _inherit = "pms_booking_engine.availability_router.helper"
    _description = "PMS Booking Engine Calendar Router Helper"

    def get_calendar(self, property_id, date_from, date_to, adults, children, rooms):
        # Anonymous endpoint: it reads as superuser and scopes every query to
        # the property explicitly.
        helper = self.sudo()
        pms_property = helper._get_bookable_property(property_id)
        if not pms_property:
            return helper._property_not_found_problem(property_id)
        helper = helper.with_company(pms_property.company_id)
        today = helper._get_property_today(pms_property)
        problem = (
            helper._check_window(today, date_from, date_to)
            or helper._check_occupancy(adults, children, rooms)
            or helper._check_calendar_cost(pms_property, date_from, date_to, rooms)
        )
        if problem:
            return problem
        window = CalendarWindow(
            pms_property=pms_property,
            check_in=date_from,
            check_out=date_to,
            adults=adults,
            children=children,
            rooms=rooms,
            today=today,
        )
        return helper._get_cached_response(
            "calendar", window, helper._get_calendar_response
        )

    def _check_window(self, today, date_from, date_to):
        """Problem response for a window that cannot be served, else None."""
        if date_to <= date_from:
            return self._problem(
                400,
                "invalid-date-range",
                _("Invalid date range"),
                _("The end of the window must be later than its first night."),
            )
        if date_from < today:
            return self._problem(
                400,
                "check-in-in-the-past",
                _("Check-in in the past"),
                _("The first night is earlier than today at the property."),
                today=today.isoformat(),
            )
        if (date_to - date_from).days > MAX_CALENDAR_NIGHTS:
            return self._problem(
                400,
                "window-too-long",
                _("Window too long"),
                _("The calendar covers up to %s nights at a time.")
                % MAX_CALENDAR_NIGHTS,
                maxNights=MAX_CALENDAR_NIGHTS,
            )
        if (date_from - today).days > MAX_DAYS_AHEAD:
            return self._problem(
                400,
                "date-out-of-window",
                _("Date out of window"),
                _("The check-in date can be up to %s days from today.")
                % MAX_DAYS_AHEAD,
                maxDaysAhead=MAX_DAYS_AHEAD,
            )
        return None

    def _check_calendar_cost(self, pms_property, date_from, date_to, rooms):
        """Problem for a window that would price too many nights, room types,
        rates and rooms at once, else None. The calendar is anonymous and each
        of them multiplies its cost: every night, the cheapest way to lodge
        the party tries the combinations of room types for the rooms searched.
        Measured with 12 room types and 4 rates, a night costs about 3.5 times
        more for 5 rooms than for one. A single night is always served."""
        cost = (
            len(self._get_room_types(pms_property))
            * len(self._get_published_pricelists(pms_property))
            * rooms
        )
        max_nights = max(1, self._get_calendar_max_evaluations() // max(cost, 1))
        if (date_to - date_from).days <= max_nights:
            return None
        return self._problem(
            400,
            "window-too-long",
            _("Window too long"),
            _("The calendar of this property covers up to %s nights at a time.")
            % max_nights,
            maxNights=max_nights,
        )

    def _get_calendar_max_evaluations(self):
        """Nights by room types by rates by rooms a calendar can price at
        once."""
        try:
            evaluations = int(
                self.env["ir.config_parameter"]
                .sudo()
                .get_param(
                    CALENDAR_MAX_EVALUATIONS_PARAM, DEFAULT_CALENDAR_MAX_EVALUATIONS
                )
            )
        except ValueError:
            evaluations = DEFAULT_CALENDAR_MAX_EVALUATIONS
        return evaluations if evaluations > 0 else DEFAULT_CALENDAR_MAX_EVALUATIONS

    def _get_calendar_response(self, window):
        with self._pricing(window):
            return self._compute_calendar_response(window)

    def _compute_calendar_response(self, window):
        pms_property = window.pms_property
        pricelists = self._get_published_pricelists(pms_property)
        currency = pricelists[:1].currency_id or pms_property.company_id.currency_id
        window.room_types = self._get_room_types(pms_property)
        if pricelists and window.room_types:
            self._load_window(window, pricelists)
        nights = [
            self._get_calendar_night(window, night, pricelists)
            if pricelists and window.room_types
            else self._unavailable_night(night)
            for night in window.nights
        ]
        return CalendarResponse(currency=currency.name, nights=nights)

    # The window, resolved once

    def _load_window(self, window, pricelists):
        """Restrictions, inventory, free rooms and prices of every night of the
        window, read once instead of night by night."""
        pms_property = window.pms_property
        room_type_ids = window.room_types.ids
        last = window.nights[-1]
        channel = pms_property.booking_engine_sale_channel_id
        for pricelist in pricelists:
            plan = pricelist.availability_plan_id
            if plan.id in window.rules:
                continue
            window.closed_boards[plan.id] = self._get_closed_boards_by_night(
                window, plan
            )
            window.rules[plan.id] = self.env[
                "pms.availability.plan.rule"
            ]._resolve_rules(
                plan.id,
                pms_property.id,
                window.check_in,
                last,
                room_type_ids=room_type_ids,
            )
            # The plan of the pricelist decides the nights a database still
            # keeps the inventory per availability plan for
            window.caps[plan.id] = (
                self.env["pms.inventory.rule"]
                .with_context(pricelist_id=pricelist.id)
                .get_inventory_caps(
                    pms_property.id,
                    window.check_in,
                    last,
                    room_type_ids=room_type_ids,
                    sale_channel_id=channel.id,
                )
            )
        window.real_avail = self.env["pms.availability"].get_real_avail_map(
            pms_property.id, window.check_in, last, room_type_ids=room_type_ids
        )
        window.capacities = {
            room_type.id: room_type.get_room_type_capacity(pms_property.id)
            for room_type in window.room_types
        }
        window.board_products = self._get_window_board_products(window, pricelists)
        # Looked up once, for the nights to share them
        self._get_tourist_tax_products(window)
        # Every night is priced in one search per pricelist and occupancy: the
        # nights read the prices loaded here
        for pricelist in pricelists:
            for occupancy in self._get_window_occupancies(window):
                if (pricelist.id, occupancy) not in window.loaded_room_prices:
                    self._load_room_prices(window, pricelist, occupancy)

    def _get_closed_boards_by_night(self, window, plan):
        """Ids of the board services the plan closes, by night."""
        rules = self.env["pms.availability.plan.board.rule"]._resolve_rules(
            plan.id, window.pms_property.id, window.check_in, window.nights[-1]
        )
        closed = {}
        for (board_id, night), rule in rules.items():
            if rule.closed:
                closed.setdefault(night, set()).add(board_id)
        return closed

    def _get_night_boards(self, window, pricelist, night):
        """Board services the pricelist sells that night, as
        product.pricelist._get_available_board_services gives them for a one
        night stay, with the board rules of the window."""
        pms_property = window.pms_property
        closed = window.closed_boards.get(pricelist.availability_plan_id.id, {})
        return pricelist.board_service_ids.filtered(
            lambda board: (
                not board.pms_property_ids or pms_property in board.pms_property_ids
            )
            and board.id not in closed.get(night, ())
        )

    def _get_night_offer_boards(self, window, pricelist, night):
        """The board services offered that night, sorted as for a one night
        stay; sorted once for the nights that make the same ones available."""
        boards = self._get_night_boards(window, pricelist, night)
        key = (pricelist.id, tuple(boards.ids))
        if key not in window.offer_boards:
            window.offer_boards[key] = self._sort_offer_boards(pricelist, boards)
        return window.offer_boards[key]

    def _get_window_occupancies(self, window):
        """Occupancies the room prices of the nights can be asked for: the
        adults of a unit, when a pricelist prices by occupancy."""
        if not self._is_priced_by_occupancy(window):
            return [None]
        biggest = max(window.capacities.values(), default=0)
        return list(range(1, min(window.adults, biggest) + 1))

    def _get_window_board_products(self, window, pricelists):
        """Every product the board services of the pricelists can make the
        guests consume, closed some night or not, to price them all at once."""
        room_only = self.env["product.template"]._room_only_board_service()
        products = self.env["product.product"]
        for board in pricelists.board_service_ids - room_only:
            for room_type in window.room_types:
                for product, _guest_type in self._get_board_products(
                    window, board, room_type, 1, 1
                ):
                    products |= product
        return products

    # Each night, as a one night stay

    def _get_night_search(self, window, night):
        """A one night stay of the window: it prices with what the window loaded."""
        return AvailabilitySearch(
            pms_property=window.pms_property,
            check_in=night,
            check_out=night + timedelta(days=1),
            adults=window.adults,
            children=window.children,
            rooms=window.rooms,
            today=window.today,
            room_types=window.room_types,
            board_products=window.board_products,
            loaded_room_prices=window.loaded_room_prices,
            room_prices=window.room_prices,
            board_prices=window.board_prices,
            price_base_products=window.price_base_products,
            billed_amounts=window.billed_amounts,
            priced_pricelist_ids=window.priced_pricelist_ids,
            priced_by_occupancy=window.priced_by_occupancy,
            tourist_tax_prices=window.tourist_tax_prices,
            tourist_tax_products=window.tourist_tax_products,
        )

    def _get_calendar_night(self, window, night, pricelists):
        search = self._get_night_search(window, night)
        options = self._get_night_options(window, search, pricelists)
        rules = {
            offer.id: window.rules[offer.pricelist.availability_plan_id.id].get(
                (offer.room_type.id, night)
            )
            for option in options
            for offer in option.offers
        }
        min_stays = {
            offer_id: max(rule.min_stay, rule.min_stay_arrival, 1) if rule else 1
            for offer_id, rule in rules.items()
        }
        lodging = self._get_shortest_lodging(search, options, min_stays)
        if lodging is None:
            return self._unavailable_night(night)
        min_nights, total = lodging
        currency = options[0].offers[0].pricelist.currency_id
        return CalendarNight(
            date=night,
            available=True,
            fromPrice=json_float_round(total, currency.decimal_places),
            minNights=min_nights if min_nights > 1 else None,
            closedToArrival=all(
                rule and rule.closed_arrival for rule in rules.values()
            ),
        )

    def _get_shortest_lodging(self, search, options, min_stays):
        """(nights, total) of the shortest stay from the night that can lodge
        the party, and of the cheapest way to lodge it in that stay; None when
        no stay can.

        An offer asking for a longer stay does not price a shorter one: the
        guest searching that stay would not find it.

        :param min_stays: minimum stay of each offer, by offer id
        """
        for nights in sorted(set(min_stays.values())):
            allowed = [
                replace(
                    option,
                    offers=[
                        offer
                        for offer in option.offers
                        if min_stays[offer.id] <= nights
                    ],
                )
                for option in options
            ]
            total = self._get_cheapest_lodging(
                search, [option for option in allowed if option.offers]
            )
            if total is not None:
                return nights, total
        return None

    def _unavailable_night(self, night):
        return CalendarNight(
            date=night,
            available=False,
            fromPrice=None,
            minNights=None,
            closedToArrival=False,
        )

    def _get_night_options(self, window, search, pricelists):
        """Room types sellable that night, each with its offers.

        Only a closed night stops a rate: minimum stays and closed arrivals
        forbid some stays, not the night, and the calendar reports them.
        """
        night = search.check_in
        options = []
        for room_type in window.room_types:
            free = window.real_avail.get((room_type.id, night), 0)
            capacity = window.capacities[room_type.id]
            if free < 1 or not capacity:
                continue
            adults, children = self._get_unit_occupancy(search, capacity)
            offers = []
            for pricelist in pricelists:
                if pricelist.id not in search.pricelist_boards:
                    boards = self._get_night_offer_boards(window, pricelist, night)
                    search.pricelist_boards[pricelist.id] = boards
                plan_id = pricelist.availability_plan_id.id
                rule = window.rules[plan_id].get((room_type.id, night))
                if rule and rule.closed:
                    continue
                cap = window.caps[plan_id].get((room_type.id, night))
                max_quantity = free if cap is None else min(free, cap)
                if max_quantity < 1:
                    continue
                for board in self._get_offer_boards(search, room_type, pricelist):
                    offer = OfferOption(
                        id=f"{pricelist.id}-{room_type.id}-{board.id or 0}",
                        pricelist=pricelist,
                        room_type=room_type,
                        board=board,
                        max_quantity=max_quantity,
                        inventory_limit=cap,
                    )
                    amount = self._get_unit_amount(search, offer, adults, children)
                    if amount is not None:
                        offers.append(offer)
            if offers:
                options.append(
                    RoomTypeOption(
                        room_type=room_type,
                        capacity=capacity,
                        available_units=free,
                        offers=offers,
                    )
                )
        return options

    def _get_cheapest_lodging(self, search, options):
        """Total of the cheapest way to lodge the party in the rooms searched,
        as the recommended rooms are put together; None when there is none."""
        best = None
        for combination in itertools.combinations_with_replacement(
            self._get_recommendation_options(search, options), search.rooms
        ):
            candidate = self._evaluate_combination(search, combination)
            if candidate and (best is None or candidate[0][1] < best):
                best = candidate[0][1]
        return best
