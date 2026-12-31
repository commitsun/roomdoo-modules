# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from datetime import date, timedelta
from unittest.mock import patch

from odoo.tests import tagged

from odoo.addons.pms_fastapi_booking_engine.routers import (
    availability as availability_module,
)

from .common import BookingEngineCase


@tagged("post_install", "-at_install")
class TestCalendar(BookingEngineCase):
    """The common case: a double at 100 a night (90 non refundable), a single at
    60 (54) and a triple at 130 (117); breakfast 8 per guest and morning; tourist
    tax 1.5 per adult and night."""

    def _get_calendar(self, nights=5, **params):
        query = {
            "from": self.check_in.isoformat(),
            "to": (self.check_in + timedelta(days=nights)).isoformat(),
            "adults": 2,
            "children": 0,
            "rooms": 1,
        }
        query.update(params)
        with self._create_test_client() as client:
            return client.get(
                f"/properties/{self.pms_property.id}/calendar", params=query
            )

    def _night(self, response, day):
        return next(
            night for night in response.json()["nights"] if night["date"] == str(day)
        )

    def _close(self, day, plans=None, room_types=None, **values):
        """A rule on the night for the room types given (every one sold by
        default), in the plans given (both by default)."""
        for plan in plans or (self.plan_flexible | self.plan_non_refundable):
            for room_type in room_types or (self.double | self.single | self.triple):
                self.env["pms.availability.plan.rule"].create(
                    {
                        "availability_plan_id": plan.id,
                        "room_type_id": room_type.id,
                        "pms_property_id": self.pms_property.id,
                        "date_from": day,
                        "date_to": day,
                        **values,
                    }
                )

    def test_one_entry_per_night_of_the_window(self):
        response = self._get_calendar(nights=5)

        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["currency"], self.pricelist_flexible.currency_id.name)
        self.assertEqual(
            [night["date"] for night in data["nights"]],
            [str(self.check_in + timedelta(days=i)) for i in range(5)],
        )
        # The cache is off in the tests: nothing for the browser to keep either
        self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_from_price_is_the_price_of_a_one_night_stay(self):
        for adults, children, rooms in ((2, 0, 1), (1, 0, 1), (2, 1, 1), (3, 0, 2)):
            calendar = self._get_calendar(
                nights=3, adults=adults, children=children, rooms=rooms
            )
            for offset in range(3):
                day = self.check_in + timedelta(days=offset)
                stay = self._get_availability(
                    checkIn=day.isoformat(),
                    checkOut=(day + timedelta(days=1)).isoformat(),
                    adults=adults,
                    children=children,
                    rooms=rooms,
                ).json()
                night = self._night(calendar, day)
                # The cheapest way to lodge the party: the recommended rooms
                # of a one night stay, in this case
                self.assertTrue(night["available"])
                self.assertEqual(
                    night["fromPrice"],
                    stay["recommended"]["price"]["total"],
                    f"{adults}A {children}N {rooms}R on {day}",
                )
        # 90 the non refundable double and 3 of tourist tax
        self.assertEqual(
            self._night(self._get_calendar(), self.check_in)["fromPrice"], 93
        )

    def test_closed_night_is_not_available(self):
        closed = self.check_in + timedelta(days=1)
        self._close(closed, closed=True)

        response = self._get_calendar(nights=3)

        self.assertFalse(self._night(response, closed)["available"])
        self.assertIsNone(self._night(response, closed)["fromPrice"])
        self.assertTrue(self._night(response, self.check_in)["available"])
        self.assertTrue(self._night(response, closed + timedelta(days=1))["available"])

    def test_sold_out_night_is_not_available(self):
        sold_out = self.check_in + timedelta(days=2)
        for room in (self.double | self.single | self.triple).room_ids:
            self._occupy(room, sold_out, sold_out + timedelta(days=1))

        response = self._get_calendar(nights=4)

        self.assertFalse(self._night(response, sold_out)["available"])
        self.assertTrue(
            self._night(response, sold_out - timedelta(days=1))["available"]
        )

    def test_night_without_inventory_on_sale_is_not_available(self):
        for room_type in self.double | self.single | self.triple:
            self.env["pms.inventory.rule"].create(
                {
                    "pms_property_id": self.pms_property.id,
                    "room_type_id": room_type.id,
                    "date_from": self.check_in,
                    "date_to": self.check_in,
                    "max_avail": 0,
                }
            )

        response = self._get_calendar(nights=2)

        self.assertFalse(self._night(response, self.check_in)["available"])
        self.assertTrue(
            self._night(response, self.check_in + timedelta(days=1))["available"]
        )

    def test_party_that_no_room_left_lodges(self):
        # Only the single is free that night: no room for two adults
        for room in (self.double | self.triple).room_ids:
            self._occupy(room, self.check_in, self.check_in + timedelta(days=1))

        response = self._get_calendar(nights=1)

        self.assertFalse(self._night(response, self.check_in)["available"])
        self.assertTrue(
            self._night(self._get_calendar(nights=1, adults=1), self.check_in)[
                "available"
            ]
        )

    def test_minimum_stay_is_the_lowest_of_the_rates(self):
        self._close(self.check_in, plans=self.plan_flexible, min_stay=3)
        self._close(self.check_in, plans=self.plan_non_refundable, min_stay_arrival=2)

        response = self._get_calendar(nights=2)

        night = self._night(response, self.check_in)
        # The night is sold, for longer stays
        self.assertTrue(night["available"])
        self.assertEqual(night["minNights"], 2)
        self.assertIsNone(
            self._night(response, self.check_in + timedelta(days=1))["minNights"]
        )

    def test_from_price_of_the_shortest_stay_that_lodges_the_party(self):
        party = {"adults": 3, "children": 0, "rooms": 2}
        unrestricted = self._night(
            self._get_calendar(nights=1, **party), self.check_in
        )["fromPrice"]
        # The single, the cheapest way to lodge the third adult, from 3 nights
        self._close(self.check_in, room_types=self.single, min_stay=3)

        night = self._night(self._get_calendar(nights=1, **party), self.check_in)

        # A one night stay without it: the price the guest finds searching it
        stay = self._get_availability(
            checkIn=self.check_in.isoformat(),
            checkOut=(self.check_in + timedelta(days=1)).isoformat(),
            **party,
        ).json()
        self.assertIsNone(night["minNights"])
        self.assertEqual(night["fromPrice"], stay["recommended"]["price"]["total"])
        self.assertGreater(night["fromPrice"], unrestricted)

        # The others from 2 nights: the shortest stay is 2 nights, still
        # without the single
        self._close(self.check_in, room_types=self.double | self.triple, min_stay=2)

        longer = self._night(self._get_calendar(nights=1, **party), self.check_in)

        self.assertTrue(longer["available"])
        self.assertEqual(longer["minNights"], 2)
        self.assertEqual(longer["fromPrice"], night["fromPrice"])

    def test_closed_to_arrival_only_when_every_rate_closes_it(self):
        self._close(self.check_in, plans=self.plan_flexible, closed_arrival=True)

        response = self._get_calendar(nights=1)

        self.assertFalse(self._night(response, self.check_in)["closedToArrival"])

        self._close(self.check_in, plans=self.plan_non_refundable, closed_arrival=True)

        response = self._get_calendar(nights=1)

        night = self._night(response, self.check_in)
        self.assertTrue(night["available"])
        self.assertTrue(night["closedToArrival"])


@tagged("post_install", "-at_install")
class TestCalendarErrors(BookingEngineCase):
    def _get(self, property_id=None, **params):
        start = date.today() + timedelta(days=5)
        query = {
            "from": start.isoformat(),
            "to": (start + timedelta(days=30)).isoformat(),
            "adults": 2,
            "children": 0,
            "rooms": 1,
        }
        query.update(params)
        with self._create_test_client() as client:
            return client.get(
                f"/properties/{property_id or self.pms_property.id}/calendar",
                params=query,
            )

    def test_window_limits(self):
        start = date.today() + timedelta(days=5)
        cases = [
            ({"to": start.isoformat()}, "invalid-date-range"),
            (
                {
                    "from": (date.today() - timedelta(days=1)).isoformat(),
                    "to": (date.today() + timedelta(days=5)).isoformat(),
                },
                "check-in-in-the-past",
            ),
            ({"to": (start + timedelta(days=94)).isoformat()}, "window-too-long"),
            (
                {
                    "from": (date.today() + timedelta(days=800)).isoformat(),
                    "to": (date.today() + timedelta(days=810)).isoformat(),
                },
                "date-out-of-window",
            ),
            ({"adults": 0}, "occupancy-out-of-range"),
        ]
        for params, error_type in cases:
            response = self._get(**params)

            self.assertEqual(response.status_code, 400, (params, response.text))
            self.assertEqual(response.json()["type"], f"/errors/{error_type}")

    def test_three_months_at_once(self):
        start = date.today() + timedelta(days=5)

        response = self._get(to=(start + timedelta(days=93)).isoformat())

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(response.json()["nights"]), 93)

    def _cap_at(self, nights):
        """Cap the cost of the calendar at that many nights of the property."""
        helper = self.env["pms_booking_engine.calendar_router.helper"]
        combinations = len(helper._get_room_types(self.pms_property)) * len(
            helper._get_published_pricelists(self.pms_property)
        )
        self.assertTrue(combinations)
        self.env["ir.config_parameter"].sudo().set_param(
            "pms_fastapi_booking_engine.calendar_max_evaluations",
            combinations * nights,
        )

    def test_window_too_costly_for_the_property(self):
        self._cap_at(10)
        start = date.today() + timedelta(days=5)

        refused = self._get(to=(start + timedelta(days=11)).isoformat())
        served = self._get(to=(start + timedelta(days=10)).isoformat())

        self.assertEqual(refused.status_code, 400, refused.text)
        self.assertEqual(refused.json()["type"], "/errors/window-too-long")
        self.assertEqual(refused.json()["maxNights"], 10)
        self.assertEqual(served.status_code, 200, served.text)
        self.assertEqual(len(served.json()["nights"]), 10)

    def test_window_too_costly_for_the_rooms_searched(self):
        # Every night, the cheapest way to lodge the party tries the
        # combinations of room types for the rooms searched: two rooms cost
        # twice as much as one
        self._cap_at(10)
        start = date.today() + timedelta(days=5)

        refused = self._get(to=(start + timedelta(days=6)).isoformat(), rooms=2)
        served = self._get(to=(start + timedelta(days=5)).isoformat(), rooms=2)

        self.assertEqual(refused.status_code, 400, refused.text)
        self.assertEqual(refused.json()["maxNights"], 5)
        self.assertEqual(served.status_code, 200, served.text)
        self.assertEqual(len(served.json()["nights"]), 5)

    def test_a_single_night_is_always_served(self):
        self.env["ir.config_parameter"].sudo().set_param(
            "pms_fastapi_booking_engine.calendar_max_evaluations", 1
        )
        start = date.today() + timedelta(days=5)

        served = self._get(to=(start + timedelta(days=1)).isoformat())
        refused = self._get(to=(start + timedelta(days=2)).isoformat())

        self.assertEqual(served.status_code, 200, served.text)
        self.assertEqual(refused.json()["maxNights"], 1)

    def test_below_the_cap_the_cache_answers(self):
        self._cap_at(10)
        self.env["ir.config_parameter"].sudo().set_param(
            "pms_fastapi_booking_engine.availability_cache_ttl", 60
        )
        availability_module._availability_cache.clear()
        self.addCleanup(availability_module._availability_cache.clear)
        helper_class = type(self.env["pms_booking_engine.calendar_router.helper"])
        compute = helper_class._get_calendar_response
        computed = []

        def counting(helper, window):
            computed.append(window.check_in)
            return compute(helper, window)

        to = (date.today() + timedelta(days=15)).isoformat()
        with patch.object(helper_class, "_get_calendar_response", counting):
            first = self._get(to=to)
            second = self._get(to=to)

        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json(), first.json())
        self.assertEqual(len(computed), 1)
        self.assertEqual(second.headers["Cache-Control"], "private, max-age=60")

    def test_unknown_property(self):
        response = self._get(property_id=999999)

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["type"], "/errors/property-not-found")
