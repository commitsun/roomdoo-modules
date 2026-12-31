# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import json
from unittest.mock import patch

from odoo.tests import HttpCase, tagged
from odoo.tools import config

from odoo.addons.fastapi.pools import fastapi_app_pool

from .common import BookingEngineCase

# X-Forwarded-For as the proxy in front of Odoo passes it on: the address the
# guest claimed, then the one the proxy saw.
CLAIMED = "198.51.100.7"
SEEN_BY_PROXY = "203.0.113.5"
FORWARDED = {
    "X-Forwarded-For": f"{CLAIMED}, {SEEN_BY_PROXY}",
    "X-Forwarded-Host": "booking.example.com",
}
# The test server is reached directly
PEER = "127.0.0.1"


@tagged("post_install", "-at_install")
class TestClientAddress(BookingEngineCase, HttpCase):
    """The address a booking keeps as the one its terms were accepted from,
    through the whole Odoo stack: Odoo resolves it, the engine only reads it."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.pms_property.booking_engine_allowed_origins = "https://booking.example.com"
        cls.endpoint = cls.env.ref(
            "pms_fastapi_booking_engine.fastapi_endpoint_booking_engine"
        )
        cls.endpoint._handle_registry_sync()
        # The routing map is cached per process: rebuild it with the route of
        # the engine, and again once the tests are rolled back.
        cls.env["ir.http"]._clear_routing_map()
        cls.addClassCleanup(cls.env["ir.http"]._clear_routing_map)

    def setUp(self):
        super().setUp()
        # A request without a session only reaches a database when the server
        # has a single one.
        self.authenticate(None, None)
        # Apps are built once and pooled: none built here may outlive the test
        fastapi_app_pool.invalidate(self.env)
        self.addCleanup(fastapi_app_pool.invalidate, self.env)

    def _book(self, headers, proxy_mode=True):
        body = {
            "checkIn": self.check_in.isoformat(),
            "checkOut": self.check_out.isoformat(),
            "adults": 2,
            "children": 0,
            "rooms": [
                {
                    "offerId": self._offer_id(self.pricelist_flexible, self.double),
                    "quantity": 1,
                }
            ],
            "extras": [],
            "holder": {
                "firstName": "Lucía",
                "lastName": "Pérez Rey",
                "email": "lucia@example.com",
                "phone": "+34600111222",
            },
            "language": "en",
            "termsAccepted": True,
            "paymentMethod": None,
            "returnUrl": "https://booking.example.com/confirmation",
            "expected": {"total": 206.0, "dueNow": 0.0},
        }
        url = f"{self.endpoint.root_path}/properties/{self.pms_property.id}/bookings"
        with patch.dict(config.options, {"proxy_mode": proxy_mode}):
            response = self.url_open(
                url,
                data=json.dumps(body),
                headers={
                    "Content-Type": "application/json",
                    "Idempotency-Key": "key-1",
                    **headers,
                },
            )
        self.assertEqual(response.status_code, 201, response.text)
        return self.env["pms.booking.engine.booking"].search(
            [("public_id", "=", response.json()["booking"]["id"])]
        )

    def test_behind_a_proxy_the_address_the_proxy_saw(self):
        booking = self._book(FORWARDED)

        self.assertEqual(booking.terms_ip, SEEN_BY_PROXY)

    def test_without_proxy_mode_forwarded_addresses_are_ignored(self):
        booking = self._book(FORWARDED, proxy_mode=False)

        self.assertEqual(booking.terms_ip, PEER)

    def test_without_forwarded_host_odoo_keeps_the_peer(self):
        # Odoo only trusts X-Forwarded-For along with X-Forwarded-Host: a
        # proxy that does not send it shows every guest with its own address.
        booking = self._book({"X-Forwarded-For": FORWARDED["X-Forwarded-For"]})

        self.assertEqual(booking.terms_ip, PEER)
