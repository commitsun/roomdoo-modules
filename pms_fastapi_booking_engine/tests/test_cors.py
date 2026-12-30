# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""The browser reads the answers of the engine only on the websites of the
properties: the origins they allow the guest to come back to from the
payment gateway."""

from unittest.mock import patch

from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .common import BookingEngineCase

WEBSITE = "https://booking.example.com"
LOCAL = "http://localhost:5173"
OTHER_WEBSITE = "https://www.other-hotel.example"
UNLISTED = "https://unlisted.example.com"
# Only an origin listed as is gets its answers: no prefix or suffix matching,
# no other scheme or port, nothing for "null".
NEAR_MISSES = (
    "null",
    "http://booking.example.com",
    "https://booking.example.com:8443",
    "https://booking.example.com.evil.example",
    "https://evil.booking.example.com",
    UNLISTED,
)


@tagged("post_install", "-at_install")
class TestCors(BookingEngineCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Written as people do, with capitals, a trailing slash and blank lines
        cls.pms_property.booking_engine_allowed_origins = (
            "https://Booking.example.com/\n\nhttp://localhost:5173"
        )
        cls.endpoint = cls.env.ref(
            "pms_fastapi_booking_engine.fastapi_endpoint_booking_engine"
        )

    def _client(self):
        # The origins are read when the app is built
        app = self.endpoint._get_app()
        # Like the dispatcher, which leaves the errors to Odoo
        self.endpoint._clear_fastapi_exception_handlers(app)
        self.default_fastapi_router = None
        return self._create_test_client(app=app)

    def _search(self, client, origin, **params):
        query = {
            "checkIn": self.check_in.isoformat(),
            "checkOut": self.check_out.isoformat(),
            "adults": 2,
            "children": 0,
            "rooms": 1,
            **params,
        }
        return client.get(
            f"/properties/{self.pms_property.id}/availability",
            params=query,
            headers={"Origin": origin},
        )

    def _preflight(self, client, origin):
        # What the browser asks before the engine creates a booking
        return client.options(
            f"/properties/{self.pms_property.id}/bookings",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type, idempotency-key",
            },
        )

    def test_the_websites_read_the_answers(self):
        with self._client() as client:
            for origin in (WEBSITE, LOCAL):
                with self.subTest(origin=origin):
                    response = self._search(client, origin)

                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(
                        response.headers.get("Access-Control-Allow-Origin"), origin
                    )
                    self.assertIn("origin", response.headers.get("Vary", "").lower())
                    exposed = response.headers.get("Access-Control-Expose-Headers")
                    self.assertIn("Location", exposed)
                    self.assertIn("Retry-After", exposed)

    def test_the_website_can_create_bookings(self):
        with self._client() as client:
            response = self._preflight(client, WEBSITE)

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers.get("Access-Control-Allow-Origin"), WEBSITE)
        self.assertIn("POST", response.headers.get("Access-Control-Allow-Methods"))
        self.assertIn(
            "idempotency-key",
            response.headers.get("Access-Control-Allow-Headers", "").lower(),
        )

    def test_other_websites_read_nothing(self):
        with self._client() as client:
            for origin in NEAR_MISSES:
                with self.subTest(origin=origin):
                    response = self._search(client, origin)
                    preflight = self._preflight(client, origin)

                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertNotIn("Access-Control-Allow-Origin", response.headers)
                    self.assertEqual(preflight.status_code, 400, preflight.text)
                    self.assertNotIn("Access-Control-Allow-Origin", preflight.headers)

    def test_the_website_reads_the_problems(self):
        with self._client() as client:
            response = self._search(client, WEBSITE, checkIn="2026-02-30")

        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.headers.get("Access-Control-Allow-Origin"), WEBSITE)

    def test_the_websites_of_every_property(self):
        self.env["pms.property"].create(
            {
                "name": "Other hotel",
                "company_id": self.env.company.id,
                "default_pricelist_id": self.pricelist_flexible.id,
                "booking_engine_allowed_origins": OTHER_WEBSITE,
            }
        )

        with self._client() as client:
            response = self._search(client, OTHER_WEBSITE)

        self.assertEqual(
            response.headers.get("Access-Control-Allow-Origin"), OTHER_WEBSITE
        )

    def test_a_wildcard_opens_nothing(self):
        with self.assertRaises(ValidationError):
            self.pms_property.booking_engine_allowed_origins = "*"
        # Saved before the origins were checked
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE pms_property SET booking_engine_allowed_origins = '*' "
            "WHERE id = %s",
            (self.pms_property.id,),
        )
        self.pms_property.invalidate_recordset(["booking_engine_allowed_origins"])

        with self._client() as client:
            response = self._search(client, UNLISTED)

        self.assertNotIn("Access-Control-Allow-Origin", response.headers)

    def test_origins_are_checked_when_saved(self):
        # The browser sends scheme://host[:port] and nothing else: anything
        # else would never match, and nothing would tell why
        for value in (
            "https://booking.example.com/booking",
            "https://booking.example.com/?lang=pt",
            "booking.example.com",
            "ftp://booking.example.com",
            "https://user@booking.example.com",
            "https://booking.example.com:99999",
            f"{WEBSITE}\n*",
        ):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                self.pms_property.booking_engine_allowed_origins = value

        # Saved as the browser sends them
        self.pms_property.booking_engine_allowed_origins = (
            "HTTPS://Booking.Example.com:443/\n"
            "https://booking.example.com\n"
            "http://LOCALHOST:5173\n"
            "https://booking.example.com:8443\n"
            "https://reservas.ñandú.example"
        )

        self.assertEqual(
            self.pms_property.booking_engine_allowed_origins.splitlines(),
            [
                WEBSITE,
                LOCAL,
                "https://booking.example.com:8443",
                "https://reservas.xn--and-6ma2c.example",
            ],
        )
        with self._client() as client:
            response = self._search(client, "https://reservas.xn--and-6ma2c.example")
        self.assertEqual(
            response.headers.get("Access-Control-Allow-Origin"),
            "https://reservas.xn--and-6ma2c.example",
        )

    def test_new_origins_build_the_app_again(self):
        endpoint_class = type(self.env["fastapi.endpoint"])
        with patch.object(endpoint_class, "_reset_app", autospec=True) as reset:
            self.pms_property.booking_engine_hold_minutes = 20
            reset.assert_not_called()

            self.pms_property.booking_engine_allowed_origins = OTHER_WEBSITE
            self.assertEqual(reset.call_count, 1)
            other = self.env["pms.property"].create(
                {
                    "name": "Other hotel",
                    "company_id": self.env.company.id,
                    "default_pricelist_id": self.pricelist_flexible.id,
                    "booking_engine_allowed_origins": WEBSITE,
                }
            )
            self.assertEqual(reset.call_count, 2)
            other.active = False
            self.assertEqual(reset.call_count, 3)
