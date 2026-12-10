import datetime
from datetime import timedelta

import pytz

from odoo import fields

from .common import CommonTestPortalAccessCodes, utc_iso

CODE_STATES = (
    "pending",
    "syncing",
    "scheduled",
    "active",
    "expired",
    "failed",
    "cancelled",
)


class TestPortalAccessCodes(CommonTestPortalAccessCodes):
    def setUp(self):
        super().setUp()
        self.folio = self._create_folio([(self.double, 3, 2, 2, 0)])
        self.reservation = self.folio.reservation_ids
        self.stay_offset = 3

    def _create_stay(self):
        """Another folio of one reservation with a completed check-in, after
        the previous one so it always finds a free room."""
        self.stay_offset += 3
        folio = self._create_folio([(self.double, self.stay_offset, 2, 1, 0)])
        self._complete_checkin(folio.reservation_ids)
        return folio

    def test_active_code(self):
        guests = self._complete_checkin(self.reservation, count=2)
        code = self._create_code(self.reservation)

        items = self._get_access_codes(self.folio)

        room = self.reservation.preferred_room_id
        self.assertEqual(
            items,
            [
                {
                    "reservationId": self.reservation.id,
                    "roomId": room.id,
                    "roomName": room.name,
                    "roomTypeName": "Double Portal",
                    "guestNames": guests.mapped("name"),
                    "status": "active",
                    "activatesAt": None,
                    "validUntil": utc_iso(code.date_to),
                }
            ],
        )
        self.assertEqual(len(items[0]["guestNames"]), 2)
        self.assertTrue(all(items[0]["guestNames"]))
        self.assertFalse(self._access_logs())

    def test_guest_names_of_the_completed_guests_only(self):
        completed = self._complete_checkin(self.reservation)
        incomplete = self.reservation.checkin_partner_ids - completed
        incomplete.write({"firstname": "Mallory", "lastname": "Incomplete"})
        self.assertNotIn(incomplete.state, ("precheckin", "onboard", "done"))
        self._create_code(self.reservation)

        items = self._get_access_codes(self.folio)

        self.assertEqual(items[0]["guestNames"], [completed.name])

    def test_no_items_without_a_completed_checkin(self):
        self._create_code(self.reservation)
        guest = self.reservation.checkin_partner_ids.sorted("id")[0]
        guest.write({"firstname": "Ann", "lastname": "Lee"})
        for state in ("dummy", "draft", "cancel"):
            with self.subTest(state=state):
                guest.write({"state": state})

                self.assertEqual(self._get_access_codes(self.folio), [])

    def test_completed_guest_states_open_the_codes(self):
        self._create_code(self.reservation)
        guest = self.reservation.checkin_partner_ids.sorted("id")[0]
        guest.write({"firstname": "Ann", "lastname": "Lee"})
        for state in ("precheckin", "onboard", "done"):
            with self.subTest(state=state):
                guest.write({"state": state})

                items = self._get_access_codes(self.folio)

                self.assertEqual(len(items), 1)
                self.assertEqual(items[0]["status"], "active")

    def test_no_items_without_smart_locks(self):
        self.rooms.write({"lock_vendor_id": False})
        self._complete_checkin(self.reservation)

        self.assertEqual(self._get_access_codes(self.folio), [])

    def test_gate_is_per_reservation(self):
        folio = self._create_folio(
            [(self.double, 3, 2, 1, 0), (self.single, 3, 2, 1, 0)]
        )
        double, single = folio.reservation_ids.sorted("id")
        for reservation in (double, single):
            self._create_code(reservation)
        self._complete_checkin(single)

        items = self._get_access_codes(folio)

        self.assertEqual([item["reservationId"] for item in items], [single.id])
        self.assertEqual(items[0]["roomId"], single.preferred_room_id.id)

        self._complete_checkin(double)

        items = self._get_access_codes(folio)

        self.assertEqual(
            [item["reservationId"] for item in items], [double.id, single.id]
        )

    def test_codes_before_their_start_are_scheduled(self):
        for state in ("scheduled", "pending", "syncing"):
            with self.subTest(state=state):
                folio = self._create_stay()
                code = self._create_code(folio.reservation_ids, state)

                items = self._get_access_codes(folio)

                self.assertEqual(len(items), 1)
                self.assertEqual(items[0]["status"], "scheduled")
                self.assertEqual(items[0]["activatesAt"], utc_iso(code.date_from))
                self.assertEqual(items[0]["validUntil"], utc_iso(code.date_to))

    def test_room_change_lists_each_live_code(self):
        self._complete_checkin(self.reservation)
        first_room = self.reservation.preferred_room_id
        second_room = (
            self.rooms.filtered(lambda room: room.room_type_id == self.double)
            - first_room
        )[:1]
        first = self._create_code(self.reservation)
        second = self._create_code(self.reservation, "scheduled", room=second_room)

        items = self._get_access_codes(self.folio)

        self.assertEqual(
            [
                (item["roomId"], item["roomName"], item["status"], item["activatesAt"])
                for item in items
            ],
            [
                (first_room.id, first_room.name, "active", None),
                (
                    second_room.id,
                    second_room.name,
                    "scheduled",
                    utc_iso(second.date_from),
                ),
            ],
        )
        self.assertEqual(items[0]["validUntil"], utc_iso(first.date_to))
        self.assertEqual(items[1]["validUntil"], utc_iso(second.date_to))
        self.assertEqual(
            {item["reservationId"] for item in items}, {self.reservation.id}
        )

    def test_room_without_code_is_scheduled_until_the_arrival(self):
        self.property.tz = "Europe/Madrid"
        guests = self._complete_checkin(self.reservation)
        self.reservation.arrival_hour = "15:30"

        items = self._get_access_codes(self.folio)

        arrival = pytz.timezone("Europe/Madrid").localize(
            datetime.datetime.combine(self.reservation.checkin, datetime.time(15, 30))
        )
        room = self.reservation.preferred_room_id
        self.assertEqual(
            items,
            [
                {
                    "reservationId": self.reservation.id,
                    "roomId": room.id,
                    "roomName": room.name,
                    "roomTypeName": "Double Portal",
                    "guestNames": guests.mapped("name"),
                    "status": "scheduled",
                    "activatesAt": utc_iso(
                        arrival.astimezone(pytz.utc).replace(tzinfo=None)
                    ),
                    "validUntil": None,
                }
            ],
        )
        self.assertNotEqual(
            items[0]["activatesAt"], f"{self.reservation.checkin}T15:30:00Z"
        )

    def test_room_without_code_nor_arrival_hour_uses_the_property_hour(self):
        self.property.tz = "Europe/Madrid"
        self.property.default_arrival_hour = "16:15"
        self._complete_checkin(self.reservation)
        self.reservation.arrival_hour = False

        items = self._get_access_codes(self.folio)

        arrival = pytz.timezone("Europe/Madrid").localize(
            datetime.datetime.combine(self.reservation.checkin, datetime.time(16, 15))
        )
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["status"], "scheduled")
        self.assertEqual(
            items[0]["activatesAt"],
            utc_iso(arrival.astimezone(pytz.utc).replace(tzinfo=None)),
        )
        self.assertIsNone(items[0]["validUntil"])

    def test_room_without_code_nor_smart_lock_is_left_out(self):
        self._complete_checkin(self.reservation)
        self.reservation.preferred_room_id.lock_vendor_id = False

        self.assertEqual(self._get_access_codes(self.folio), [])

    def test_failed_cancelled_and_expired_codes_are_unavailable(self):
        for state in ("failed", "cancelled", "expired"):
            with self.subTest(state=state):
                folio = self._create_stay()
                code = self._create_code(folio.reservation_ids, state)

                items = self._get_access_codes(folio)

                self.assertEqual(len(items), 1)
                self.assertEqual(items[0]["status"], "unavailable")
                self.assertIsNone(items[0]["activatesAt"])
                self.assertEqual(items[0]["validUntil"], utc_iso(code.date_to))

    def test_most_recent_unusable_code_is_listed(self):
        self._complete_checkin(self.reservation)
        other_room = (
            self.rooms.filtered(lambda room: room.room_type_id == self.double)
            - self.reservation.preferred_room_id
        )[:1]
        self._create_code(self.reservation, "expired")
        self._create_code(self.reservation, "failed")
        latest = self._create_code(
            self.reservation,
            "cancelled",
            room=other_room,
            date_to=fields.Datetime.now() + timedelta(days=5),
        )

        items = self._get_access_codes(self.folio)

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["roomId"], other_room.id)
        self.assertEqual(items[0]["status"], "unavailable")
        self.assertEqual(items[0]["validUntil"], utc_iso(latest.date_to))

    def test_live_code_hides_the_unusable_ones(self):
        self._complete_checkin(self.reservation)
        self._create_code(self.reservation, "expired")
        active = self._create_code(self.reservation)
        self._create_code(self.reservation, "failed")

        items = self._get_access_codes(self.folio)

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["status"], "active")
        self.assertEqual(items[0]["validUntil"], utc_iso(active.date_to))

    def test_cancelled_and_done_reservations_are_left_out(self):
        for close in ("cancel", "done"):
            with self.subTest(state=close):
                folio = self._create_folio([(self.single, 3, 2, 1, 0)])
                reservation = folio.reservation_ids
                if close == "cancel":
                    reservation.action_cancel()
                else:
                    reservation.write({"state": "done"})
                self.assertEqual(reservation.state, close)
                # A completed guest and an active code, as left until the
                # vendor revokes the code.
                guest = self._complete_checkin(reservation)
                self.assertEqual(guest.state, "precheckin")
                self._create_code(reservation)

                self.assertEqual(self._get_access_codes(folio), [])

    def test_no_pin_in_any_state(self):
        for state in CODE_STATES:
            with self.subTest(state=state):
                folio = self._create_stay()
                self._create_code(folio.reservation_ids, state)

                items = self._get_access_codes(folio)

                self.assertEqual(len(items), 1)
                self.assertNotIn("pin", items[0])
        self.assertFalse(self._access_logs())


class TestPortalAccessCodeTokens(CommonTestPortalAccessCodes):
    """The access code routes answer an unknown token as the other portal
    routes do, and reveal nothing then."""

    def test_unknown_and_unreachable_tokens_are_not_found(self):
        unknown = self._get("/portal/not-a-real-token/folio")
        self.assertEqual(unknown.status_code, 404)
        quotation = self._create_folio([(self.double, 3, 2, 1, 0)])
        self._complete_checkin(quotation.reservation_ids)
        self._create_code(quotation.reservation_ids)
        quotation.write({"state": "draft"})
        tokens = ("not-a-real-token", "%00", "%25", quotation.access_token)
        for token in tokens:
            for method, route in (
                ("GET", "access-codes"),
                ("POST", "access-codes/reveal"),
            ):
                with self.subTest(token=token, method=method):
                    response = self._request(method, self._url(token, route))

                    self._assert_problem(response, 404, "/errors/portal-link-not-found")
                    self.assertEqual(response.json(), unknown.json())
        self.assertFalse(self._access_logs())

    def test_routes_are_served_by_the_portal_app_only(self):
        paths = {"/portal/{token}/access-codes", "/portal/{token}/access-codes/reveal"}
        portal_paths = {route.path for route in self.portal_app._get_app().routes}
        staff = self.env["fastapi.endpoint"].new({"app": "pms_api"})
        staff_paths = {
            route.path
            for router in staff._get_fastapi_routers()
            for route in router.routes
        }

        self.assertTrue(paths <= portal_paths)
        self.assertFalse(paths & staff_paths)
