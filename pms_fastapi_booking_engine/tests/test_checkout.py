# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from datetime import timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import psycopg2

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .common import BookingEngineCase

RETURN_URL = "https://booking.example.com/confirmation"
REDIRECT = {
    "type": "redirect",
    "method": "POST",
    "url": "https://gateway.example.com/pay",
    "fields": {"order": "1"},
}


@tagged("post_install", "-at_install")
class TestCheckout(BookingEngineCase):
    """Prices of the common case: the double is 100 a night (90 non
    refundable), the single 60 (54); the tourist tax is 1.5 per adult and
    night. The non refundable rooms are paid now with their tourist tax, the
    rest at the property."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tourist_tax.list_price = 1.5
        cls.pms_property.booking_engine_allowed_origins = (
            "https://booking.example.com\nhttp://localhost:5173"
        )
        journal = cls.env["account.journal"].create(
            {"name": "Gateway", "type": "bank", "code": "BEGW"}
        )
        cls.provider = cls.env["payment.provider"].create(
            {
                "name": "Card gateway",
                "code": "none",
                "state": "test",
                "is_published": True,
                "company_id": cls.env.company.id,
                "journal_id": journal.id,
                "pms_property_ids": [(6, 0, cls.pms_property.ids)],
            }
        )
        provider = cls.provider
        cls.startClassPatcher(
            patch.object(
                type(cls.env["payment.provider"]),
                "_get_booking_engine_payment_method",
                lambda self: "card" if self == provider else None,
            )
        )
        cls.startClassPatcher(
            patch.object(
                type(cls.env["payment.transaction"]),
                "_get_booking_engine_next_action",
                lambda self: dict(REDIRECT),
            )
        )

    def _selection(self, rooms, adults=2, children=0):
        return {
            "checkIn": self.check_in.isoformat(),
            "checkOut": self.check_out.isoformat(),
            "adults": adults,
            "children": children,
            "rooms": [
                {"offerId": offer_id, "quantity": quantity}
                for offer_id, quantity in rooms
            ],
            "extras": [],
        }

    def _preview(self, rooms, **kwargs):
        with self._create_test_client() as client:
            return client.post(
                f"/properties/{self.pms_property.id}/bookings/preview",
                json=self._selection(rooms, **kwargs),
            )

    def _booking_request(self, rooms, total, due_now, **kwargs):
        body = self._selection(rooms)
        body.update(
            {
                "holder": {
                    "firstName": "Lucía",
                    "lastName": "Pérez Rey",
                    "email": "lucia@example.com",
                    "phone": "+34600111222",
                    "country": "ES",
                },
                "arrivalTime": "18:30",
                "requests": "Cot, if possible",
                "language": "en",
                "marketingOptIn": False,
                "termsAccepted": True,
                "paymentMethod": "card" if due_now else None,
                "returnUrl": RETURN_URL,
                "expected": {"total": total, "dueNow": due_now},
            }
        )
        body.update(kwargs)
        return body

    def _create(self, body, key="key-1", headers=None, client_address=None):
        """POST the booking; client_address is the address of the guest as
        Odoo resolved it (the test client otherwise)."""
        headers = {**({"Idempotency-Key": key} if key else {}), **(headers or {})}
        testclient_kwargs = {"client": client_address} if client_address else None
        with self._create_test_client(testclient_kwargs=testclient_kwargs) as client:
            return client.post(
                f"/properties/{self.pms_property.id}/bookings",
                json=body,
                headers=headers,
            )

    def _get(self, booking_id, token):
        with self._create_test_client() as client:
            return client.get(
                f"/bookings/{booking_id}",
                headers={"Authorization": f"Bearer {token}"},
            )

    def _booking(self, response):
        return self.env["pms.booking.engine.booking"].search(
            [("public_id", "=", response.json()["booking"]["id"])]
        )

    def _flexible_double(self):
        return self._offer_id(self.pricelist_flexible, self.double)

    def _non_refundable_double(self):
        return self._offer_id(self.pricelist_non_refundable, self.double)

    # Preview

    def test_preview_flexible_pays_at_property(self):
        response = self._preview([(self._flexible_double(), 1)])

        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["stay"]["nights"], 2)
        (room,) = data["rooms"]
        self.assertEqual(room["roomTypeId"], str(self.double.id))
        self.assertEqual((room["adults"], room["children"]), (2, 0))
        self.assertEqual(room["price"]["total"], 200.0)
        self.assertEqual(
            data["price"],
            {
                "currency": self.pricelist_flexible.currency_id.name,
                "rooms": 200.0,
                "extras": 0.0,
                "touristTax": 6.0,
                "discount": 0.0,
                "total": 206.0,
            },
        )
        self.assertEqual(
            data["payment"], {"dueNow": 0.0, "later": [], "atProperty": 206.0}
        )
        self.assertEqual(data["paymentMethods"], [])
        self.assertEqual(data["ratePlans"][0]["cancellation"]["type"], "free")

    def test_preview_non_refundable_pays_now(self):
        response = self._preview([(self._non_refundable_double(), 1)])

        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        price = data["rooms"][0]["price"]
        self.assertEqual(price["total"], 180.0)
        self.assertEqual(price["original"], 200.0)
        self.assertEqual(price["discount"]["percent"], 10.0)
        self.assertEqual(data["price"]["discount"], 20.0)
        self.assertEqual(data["price"]["total"], 186.0)
        # The tourist tax is paid with the room
        self.assertEqual(
            data["payment"], {"dueNow": 186.0, "later": [], "atProperty": 0.0}
        )
        self.assertEqual(data["paymentMethods"], ["card"])

    def test_preview_without_provider_pays_at_property(self):
        self.provider.state = "disabled"

        response = self._preview([(self._non_refundable_double(), 1)])

        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(
            data["payment"], {"dueNow": 0.0, "later": [], "atProperty": 186.0}
        )
        self.assertEqual(data["paymentMethods"], [])

    def test_preview_distributes_guests(self):
        response = self._preview(
            [
                (self._flexible_double(), 1),
                (self._offer_id(self.pricelist_non_refundable, self.single), 1),
            ],
            adults=3,
        )

        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(
            [(room["adults"], room["price"]["total"]) for room in data["rooms"]],
            [(2, 200.0), (1, 108.0)],
        )
        self.assertEqual(data["price"]["touristTax"], 9.0)
        self.assertEqual(data["price"]["total"], 317.0)
        # The non refundable single, with its tourist tax
        self.assertEqual(data["payment"]["dueNow"], 111.0)
        self.assertEqual(data["payment"]["atProperty"], 206.0)
        self.assertEqual(len(data["ratePlans"]), 2)

    def test_preview_offer_unavailable(self):
        unknown = self._offer_id(self.pricelist_flexible, self.suite)

        response = self._preview([(unknown, 1)])

        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["type"], "/errors/offer-unavailable")
        self.assertEqual(response.json()["offerIds"], [unknown])

        # The property has one single room
        single = self._offer_id(self.pricelist_flexible, self.single)
        response = self._preview([(single, 2)], adults=2)

        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["offerIds"], [single])

        response = self._preview([("not-an-offer", 1)])

        self.assertEqual(response.status_code, 409, response.text)

    def test_preview_occupancy_not_covered(self):
        response = self._preview([(self._flexible_double(), 2)], adults=1)

        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["type"], "/errors/occupancy-not-covered")

        response = self._preview([(self._flexible_double(), 1)], adults=3)

        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["type"], "/errors/occupancy-not-covered")

    def test_preview_extras_not_available(self):
        body = self._selection([(self._flexible_double(), 1)])
        body["extras"] = [{"extraId": "parking", "quantity": 1}]

        with self._create_test_client() as client:
            response = client.post(
                f"/properties/{self.pms_property.id}/bookings/preview", json=body
            )

        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["extraIds"], ["parking"])

    # Creation

    def test_create_without_payment_confirms(self):
        response = self._create(
            self._booking_request([(self._flexible_double(), 1)], 206.0, 0.0)
        )

        self.assertEqual(response.status_code, 201, response.text)
        data = response.json()
        self.assertEqual(data["nextAction"], {"type": "none"})
        self.assertEqual(data["booking"]["status"], "confirmed")
        self.assertIsNone(data["booking"]["expiresAt"])
        self.assertTrue(data["accessToken"])
        self.assertTrue(
            response.headers["Location"].endswith(f"/bookings/{data['booking']['id']}")
        )
        booking = self._booking(response)
        folio = booking.folio_id
        self.assertEqual(data["booking"]["code"], folio.name)
        self.assertEqual(folio.sale_channel_origin_id, self.engine_channel)
        self.assertEqual(folio.partner_name, "Lucía Pérez Rey")
        self.assertEqual(folio.email, "lucia@example.com")
        reservation = folio.reservation_ids
        self.assertEqual(reservation.state, "confirm")
        self.assertEqual(reservation.pricelist_id, self.pricelist_flexible)
        # Room Only: no board service, and the reservation keeps it so
        self.assertFalse(reservation.board_service_id)
        self.assertTrue(reservation.board_service_manual)
        self.assertEqual(reservation.arrival_hour, "18:30")
        self.assertTrue(
            reservation.service_ids.filtered(lambda s: s.product_id.is_tourist_tax)
        )
        self.assertAlmostEqual(folio.amount_total, 206.0)
        self.assertTrue(booking.terms_accepted_at)

    def test_terms_ip_is_the_address_odoo_resolved(self):
        # A forwarded address sent by the guest is not taken for its own: the
        # address is the one Odoo resolved, from the proxy with proxy_mode.
        response = self._create(
            self._booking_request([(self._flexible_double(), 1)], 206.0, 0.0),
            headers={"X-Forwarded-For": "198.51.100.7"},
            client_address=("203.0.113.5", 50000),
        )

        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(self._booking(response).terms_ip, "203.0.113.5")

    def test_create_with_board_bills_what_the_guest_was_shown(self):
        offer_id = self._offer_id(
            self.pricelist_flexible, self.double, self.board_breakfast
        )
        # Room 200, breakfast 8 per guest and morning, tourist tax 6
        response = self._create(self._booking_request([(offer_id, 1)], 238.0, 0.0))

        self.assertEqual(response.status_code, 201, response.text)
        folio = self._booking(response).folio_id
        reservation = folio.reservation_ids
        self.assertEqual(reservation.board_service_id, self.board_breakfast)
        board_services = reservation.service_ids.filtered("is_board_service")
        self.assertEqual(board_services.product_id, self.breakfast)
        self.assertEqual(
            board_services.service_line_ids.mapped("date"),
            [self.check_in + timedelta(days=1), self.check_out],
        )
        self.assertAlmostEqual(folio.amount_total, 238.0)

    def test_create_with_occupancy_price_bills_what_the_guest_was_shown(self):
        # One adult in a double pays 30 less a night
        self.double.default_occupancy = 2
        self.env["pms.pricelist.occupancy"].create(
            {
                "pricelist_id": self.pricelist_flexible.id,
                "room_type_id": self.double.id,
                "decrease_mode": "amount",
                "decrease_value": 30.0,
            }
        )
        offer_id = self._flexible_double()
        preview = self._preview([(offer_id, 1)], adults=1)
        self.assertEqual(preview.status_code, 200, preview.text)
        total = preview.json()["price"]["total"]
        # 70 a night and the tourist tax of one adult
        self.assertEqual(total, 143.0)
        body = self._booking_request([(offer_id, 1)], total, 0.0)
        body["adults"] = 1

        response = self._create(body)

        self.assertEqual(response.status_code, 201, response.text)
        self.assertAlmostEqual(self._booking(response).folio_id.amount_total, total)

    def test_create_with_legacy_board_bills_what_the_guest_was_shown(self):
        # Board services migrated from the board services by room type: they
        # consume products of their own, priced by board service, guest type
        # and room type, and are offered only in their room types
        if "board_component_ids" not in self.env["product.template"]._fields:
            self.skipTest("No board services migrated from the old model")
        buffet, kids_breakfast = (
            self.env["product.product"].create(
                {
                    "name": name,
                    "per_day": True,
                    "per_person": True,
                    "consumed_on": "after",
                    "taxes_id": [(6, 0, [])],
                }
            )
            for name in ("Buffet", "Kids breakfast")
        )
        board = self.env["product.template"].create(
            {
                "name": "Breakfast by room type",
                "default_code": "ADL",
                "type": "service",
                "is_board_service": True,
                "list_price": 0.0,
                "taxes_id": [(6, 0, [])],
                "board_component_ids": [
                    (0, 0, {"product_id": buffet.id, "board_guest_type": "adults"}),
                    (
                        0,
                        0,
                        {
                            "product_id": kids_breakfast.id,
                            "board_guest_type": "children",
                        },
                    ),
                ],
                "board_room_type_ids": [(6, 0, self.double.ids)],
            }
        )
        Item = self.env["product.pricelist.item"]
        for product, guest_type, price in (
            (buffet, "adults", 7.0),
            (kids_breakfast, "children", 3.0),
        ):
            Item.create(
                {
                    "pricelist_id": self.pricelist_flexible.id,
                    "applied_on": "0_product_variant",
                    "product_id": product.id,
                    "compute_price": "fixed",
                    "fixed_price": price,
                    "board_service_tmpl_id": board.id,
                    "board_guest_type": guest_type,
                    "pms_room_type_ids": [(6, 0, self.double.ids)],
                }
            )
        self.pricelist_flexible.board_service_ids = [(4, board.id)]
        offer_id = self._offer_id(self.pricelist_flexible, self.double, board)

        preview = self._preview([(offer_id, 1)], adults=1, children=1)

        self.assertEqual(preview.status_code, 200, preview.text)
        total = preview.json()["price"]["total"]
        # Room 200, buffet 7 and kids breakfast 3 every morning, tourist tax
        # of the adult
        self.assertEqual(total, 223.0)
        body = self._booking_request([(offer_id, 1)], total, 0.0)
        body.update({"adults": 1, "children": 1})
        response = self._create(body)
        self.assertEqual(response.status_code, 201, response.text)
        folio = self._booking(response).folio_id
        self.assertEqual(
            folio.reservation_ids.service_ids.filtered("is_board_service").product_id,
            buffet | kids_breakfast,
        )
        self.assertAlmostEqual(folio.amount_total, total)
        # Not offered in the single
        single_offers = self._offer_id(self.pricelist_flexible, self.single, board)
        self.assertEqual(self._preview([(single_offers, 1)], adults=1).status_code, 409)

    def test_create_lost_to_a_concurrent_booking(self):
        # Two guests booking the last room at once can both create the
        # availability row of a night: the one that loses searches again
        helper_class = type(self.env["pms_booking_engine.checkout_router.helper"])
        create_folio = helper_class._create_folio

        def racing(helper, quote, request):
            create_folio(helper, quote, request)
            raise psycopg2.errors.UniqueViolation("duplicate key value")

        folios = self.env["pms.folio"].search_count([])
        with patch.object(helper_class, "_create_folio", racing):
            response = self._create(
                self._booking_request([(self._flexible_double(), 1)], 206.0, 0.0)
            )

        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["type"], "/errors/offer-unavailable")
        self.assertEqual(response.json()["offerIds"], [self._flexible_double()])
        # Nothing of the lost booking is left
        self.assertEqual(self.env["pms.folio"].search_count([]), folios)
        self.assertFalse(self.env["pms.booking.engine.booking"].search([]))

    def test_create_refused_when_the_folio_bills_another_price(self):
        # The PMS prices the stay otherwise than the engine did: nothing is
        # booked at a price the guest was not shown
        helper_class = type(self.env["pms_booking_engine.checkout_router.helper"])
        create_folio = helper_class._create_folio

        def priced_otherwise(helper, quote, request):
            folio = create_folio(helper, quote, request)
            folio.reservation_ids.reservation_line_ids[:1].price += 10
            return folio

        counts = {
            model: self.env[model].search_count([])
            for model in ("pms.folio", "pms.reservation", "payment.transaction")
        }
        with patch.object(helper_class, "_create_folio", priced_otherwise):
            # Logged as an error: somebody has to look at the rate
            with self.assertLogs(
                "odoo.addons.pms_fastapi_booking_engine.routers.checkout",
                level="ERROR",
            ):
                response = self._create(
                    self._booking_request(
                        [(self._non_refundable_double(), 1)], 186.0, 186.0
                    )
                )

        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["type"], "/errors/price-changed")
        # A new preview would show the same price: the guest searches again
        self.assertNotIn("preview", response.json())
        for model, count in counts.items():
            self.assertEqual(self.env[model].search_count([]), count, model)
        self.assertFalse(self.env["pms.booking.engine.booking"].search([]))

    def test_concurrency_error_is_not_taken_for_a_mail_error(self):
        booking = self._booking(
            self._create(
                self._booking_request([(self._flexible_double(), 1)], 206.0, 0.0)
            )
        )
        self.pms_property.property_confirmed_template = self.env.ref(
            "pms.confirmed_reservation_email"
        )
        Template = type(self.env["mail.template"])

        # A failing mail does not undo the booking
        with patch.object(Template, "send_mail", side_effect=ValueError("SMTP")):
            with self.assertLogs(
                "odoo.addons.pms_fastapi_booking_engine.models."
                "pms_booking_engine_booking",
                level="ERROR",
            ):
                booking._send_confirmation_mail()
        # A concurrency error goes up, for Odoo to retry the request
        with patch.object(
            Template,
            "send_mail",
            side_effect=psycopg2.errors.SerializationFailure("concurrent update"),
        ):
            with self.assertRaises(psycopg2.OperationalError):
                booking._send_confirmation_mail()

    def test_create_replay_and_key_reused(self):
        body = self._booking_request([(self._flexible_double(), 1)], 206.0, 0.0)
        first = self._create(body)

        replay = self._create(body)

        self.assertEqual(replay.status_code, 201, replay.text)
        self.assertEqual(replay.json()["booking"]["id"], first.json()["booking"]["id"])
        self.assertEqual(replay.json()["accessToken"], first.json()["accessToken"])
        self.assertEqual(
            self.env["pms.booking.engine.booking"].search_count(
                [("idempotency_key", "=", "key-1")]
            ),
            1,
        )

        body["requests"] = "Another one"
        reused = self._create(body)

        self.assertEqual(reused.status_code, 400, reused.text)
        self.assertEqual(reused.json()["type"], "/errors/idempotency-key-reused")

    def test_create_rejections(self):
        rooms = [(self._flexible_double(), 1)]

        response = self._create(self._booking_request(rooms, 206.0, 0.0), key=None)
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["field"], "Idempotency-Key")

        response = self._create(
            self._booking_request(rooms, 206.0, 0.0, termsAccepted=False), key="k2"
        )
        self.assertEqual(response.json()["type"], "/errors/terms-not-accepted")

        response = self._create(
            self._booking_request(
                rooms, 206.0, 0.0, returnUrl="https://evil.example.com/x"
            ),
            key="k3",
        )
        self.assertEqual(response.json()["type"], "/errors/return-url-not-allowed")

        response = self._create(self._booking_request(rooms, 199.0, 0.0), key="k4")
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["type"], "/errors/price-changed")
        self.assertEqual(response.json()["preview"]["price"]["total"], 206.0)

        response = self._create(
            self._booking_request(rooms, 206.0, 0.0, paymentMethod="card"), key="k5"
        )
        self.assertEqual(
            response.json()["type"], "/errors/payment-method-not-available"
        )
        self.assertFalse(
            self.env["pms.booking.engine.booking"].search(
                [("pms_property_id", "=", self.pms_property.id)]
            )
        )

    def test_create_returns_to_the_origin_with_its_default_port(self):
        # The same website, with the port the scheme has anyway
        response = self._create(
            self._booking_request(
                [(self._flexible_double(), 1)],
                206.0,
                0.0,
                returnUrl="https://booking.example.com:443/confirmation",
            )
        )

        self.assertEqual(response.status_code, 201, response.text)

        response = self._create(
            self._booking_request(
                [(self._flexible_double(), 1)],
                206.0,
                0.0,
                returnUrl="https://guest@booking.example.com/confirmation",
            ),
            key="key-2",
        )
        self.assertEqual(response.json()["type"], "/errors/return-url-not-allowed")

    def test_create_takes_one_email_address(self):
        # The confirmation goes where the holder says: one address, never a
        # list the property would mail all at once
        self.pms_property.property_confirmed_template = self.env[
            "mail.template"
        ].create(
            {
                "name": "Booking confirmed",
                "model_id": self.env.ref("pms.model_pms_folio").id,
                "subject": "Your booking",
                "body_html": "<p>Booked</p>",
            }
        )
        for number, email in enumerate(
            (
                "lucia@example.com, eva@example.org",
                "lucia@example.com;eva@example.org",
                "lucia@example.com eva@example.org",
                "Lucía <eva@example.org>",
                "eva@example",
                "not-an-email",
            )
        ):
            response = self._book_unpaid(f"key-{number}", email=email, days=number)
            self.assertEqual(response.status_code, 422, f"{email}: {response.text}")
            self.assertEqual(response.json()["detail"][0]["loc"][-1], "email")
        self.assertFalse(self.env["pms.booking.engine.booking"].search([]))
        self.assertFalse(
            self.env["mail.mail"].search([("email_to", "ilike", "eva@example.org")])
        )

        response = self._book_unpaid("key-9", email="  Lucia@Example.com ")

        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(self._booking(response).holder_email, "Lucia@Example.com")
        self.assertTrue(
            self.env["mail.mail"].search([("email_to", "ilike", "lucia@example.com")])
        )

    def test_create_refuses_texts_too_long(self):
        rooms = [(self._flexible_double(), 1)]
        for number, (field_name, value) in enumerate(
            (
                ("firstName", "L" * 101),
                ("lastName", "P" * 10000),
                ("phone", "6" * 33),
                ("email", f"{'l' * 250}@example.com"),
                ("country", "ESP"),
            )
        ):
            body = self._booking_request(rooms, 206.0, 0.0)
            body["holder"][field_name] = value
            response = self._create(body, key=f"key-{number}")
            self.assertEqual(
                response.status_code, 422, f"{field_name}: {response.text}"
            )
        body = self._booking_request(rooms, 206.0, 0.0, requests="R" * 1001)
        response = self._create(body, key="key-requests")
        self.assertEqual(response.status_code, 422, response.text)
        self.assertFalse(self.env["pms.booking.engine.booking"].search([]))

    # Unpaid bookings

    def _book_unpaid(self, key, email="lucia@example.com", days=0, **kwargs):
        """A flexible double paid at the property, some days later than the
        common stay: there is always a room for it."""
        check_in = self.check_in + timedelta(days=days)
        body = self._booking_request(
            [(self._flexible_double(), 1)],
            206.0,
            0.0,
            checkIn=check_in.isoformat(),
            checkOut=(check_in + timedelta(days=2)).isoformat(),
        )
        body["holder"]["email"] = email
        return self._create(body, key=key, **kwargs)

    def _make_older(self, booking, minutes):
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE pms_booking_engine_booking "
            "SET create_date = create_date - %s * interval '1 minute' WHERE id = %s",
            (minutes, booking.id),
        )
        booking.invalidate_recordset(["create_date"])

    def _assert_too_many(self, response):
        self.assertEqual(response.status_code, 429, response.text)
        problem = response.json()
        self.assertEqual(problem["type"], "/errors/too-many-bookings")
        self.assertEqual(response.headers["Retry-After"], str(problem["retryAfter"]))
        return problem["retryAfter"]

    def test_unpaid_bookings_per_email(self):
        self.pms_property.booking_engine_quota_per_email = 2
        for number in range(2):
            response = self._book_unpaid(f"key-{number}", days=3 * number)
            self.assertEqual(response.status_code, 201, response.text)

        # The same email, whatever its case
        response = self._book_unpaid("key-2", email="Lucia@Example.com", days=6)

        retry_after = self._assert_too_many(response)
        # Free again when the first one leaves the period of an hour
        self.assertTrue(0 < retry_after <= 3600, retry_after)
        self.assertEqual(
            self.env["pms.booking.engine.booking"].search_count(
                [("pms_property_id", "=", self.pms_property.id)]
            ),
            2,
        )
        # The retry of a booking already made still gets its answer
        self.assertEqual(self._book_unpaid("key-0").status_code, 201)
        # Another guest books
        response = self._book_unpaid("key-3", email="marta@example.com", days=6)
        self.assertEqual(response.status_code, 201, response.text)

    def test_unpaid_bookings_limit_is_logged(self):
        # Above INFO, where somebody watches: a robot at work, or limits too
        # low for the property
        self.pms_property.booking_engine_quota_per_email = 1
        self._book_unpaid("key-0")

        with self.assertLogs(
            "odoo.addons.pms_fastapi_booking_engine.routers.checkout",
            level="WARNING",
        ) as logs:
            self._assert_too_many(self._book_unpaid("key-1", days=3))

        self.assertIn(
            f"limit of unpaid bookings by email reached at property "
            f"{self.pms_property.id}",
            logs.output[0],
        )

    def test_unpaid_bookings_per_ip_address(self):
        self.pms_property.booking_engine_quota_per_ip = 2
        guest = ("203.0.113.5", 50000)
        for number in range(2):
            response = self._book_unpaid(
                f"key-{number}",
                email=f"guest{number}@example.com",
                days=3 * number,
                client_address=guest,
            )
            self.assertEqual(response.status_code, 201, response.text)

        response = self._book_unpaid(
            "key-2", email="guest2@example.com", days=6, client_address=guest
        )

        self._assert_too_many(response)
        # A forwarded address sent by the guest does not get past it
        response = self._book_unpaid(
            "key-2",
            email="guest2@example.com",
            days=6,
            client_address=guest,
            headers={"X-Forwarded-For": "198.51.100.7"},
        )
        self._assert_too_many(response)
        response = self._book_unpaid(
            "key-2",
            email="guest2@example.com",
            days=6,
            client_address=("203.0.113.6", 50000),
        )
        self.assertEqual(response.status_code, 201, response.text)

    def test_unpaid_bookings_per_email_whatever_its_form(self):
        # One mailbox counts once, however the guest writes it
        self.pms_property.booking_engine_quota_per_email = 1
        response = self._book_unpaid("key-0", email="lucia.perez@gmail.com")
        self.assertEqual(response.status_code, 201, response.text)
        for number, email in enumerate(
            (
                "Lucia.Perez@Gmail.com",
                "lucia.perez+booking@gmail.com",
                "luciaperez@gmail.com",
                "l.u.c.i.a.perez@googlemail.com",
            ),
            start=1,
        ):
            response = self._book_unpaid(f"key-{number}", email=email, days=3 * number)
            self._assert_too_many(response)

        # Elsewhere a dot makes another mailbox; a tag does not
        response = self._book_unpaid("key-5", email="lucia.perez@example.com", days=15)
        self.assertEqual(response.status_code, 201, response.text)
        response = self._book_unpaid("key-6", email="luciaperez@example.com", days=18)
        self.assertEqual(response.status_code, 201, response.text)
        response = self._book_unpaid(
            "key-7", email="Lucia.Perez+1@Example.com", days=21
        )
        self._assert_too_many(response)

    def test_unpaid_bookings_per_ip_address_by_client(self):
        # A client usually has a whole IPv6 /64, and an IPv4 address can come
        # in its IPv6 form
        self.pms_property.booking_engine_quota_per_ip = 1
        response = self._book_unpaid(
            "key-0", email="guest0@example.com", client_address=("2001:db8::1", 50000)
        )
        self.assertEqual(response.status_code, 201, response.text)
        # The conditions keep the address as it came
        self.assertEqual(self._booking(response).terms_ip, "2001:db8::1")
        response = self._book_unpaid(
            "key-1",
            email="guest1@example.com",
            days=3,
            client_address=("2001:db8::2", 50000),
        )
        self._assert_too_many(response)
        response = self._book_unpaid(
            "key-2",
            email="guest2@example.com",
            days=6,
            client_address=("2001:db8:0:1::1", 50000),
        )
        self.assertEqual(response.status_code, 201, response.text)

        response = self._book_unpaid(
            "key-3",
            email="guest3@example.com",
            days=9,
            client_address=("192.0.2.1", 50000),
        )
        self.assertEqual(response.status_code, 201, response.text)
        response = self._book_unpaid(
            "key-4",
            email="guest4@example.com",
            days=12,
            client_address=("::ffff:192.0.2.1", 50000),
        )
        self._assert_too_many(response)

    def test_unpaid_bookings_per_property(self):
        self.pms_property.booking_engine_quota_per_property = 2
        for number in range(2):
            response = self._book_unpaid(
                f"key-{number}",
                email=f"guest{number}@example.com",
                days=3 * number,
                client_address=(f"203.0.113.{number + 1}", 50000),
            )
            self.assertEqual(response.status_code, 201, response.text)

        response = self._book_unpaid(
            "key-2",
            email="guest2@example.com",
            days=6,
            client_address=("203.0.113.3", 50000),
        )

        self._assert_too_many(response)

    def test_unpaid_bookings_count_holds_until_paid(self):
        self.pms_property.booking_engine_quota_per_email = 1
        hold = self._create(
            self._booking_request([(self._non_refundable_double(), 1)], 186.0, 186.0),
            key="key-hold",
        )
        self.assertEqual(hold.status_code, 201, hold.text)

        # The hold keeps its room without a payment
        self._assert_too_many(self._book_unpaid("key-1", days=3))

        self._booking(hold).transaction_ids._set_done()

        response = self._book_unpaid("key-1", days=3)
        self.assertEqual(response.status_code, 201, response.text)
        # The booking paid at the property counts, not the paid one
        self._assert_too_many(self._book_unpaid("key-2", days=6))

    def test_unpaid_bookings_period_restarts(self):
        self.pms_property.booking_engine_quota_per_email = 1
        first = self._booking(self._book_unpaid("key-0"))
        # Made 50 minutes ago, it leaves the period of an hour in 10
        self._make_older(first, 50)

        retry_after = self._assert_too_many(self._book_unpaid("key-1", days=3))

        self.assertTrue(0 < retry_after <= 600, retry_after)
        self._make_older(first, 11)
        response = self._book_unpaid("key-1", days=3)
        self.assertEqual(response.status_code, 201, response.text)

    def _whole_property_body(self, check_in, nights, email):
        """The four rooms with prices for that many nights, paid at the
        property: 4 rooms by 30 nights at most are 120 room-nights."""
        rooms = [
            (self._flexible_double(), 2),
            (self._offer_id(self.pricelist_flexible, self.single), 1),
            (self._offer_id(self.pricelist_flexible, self.triple), 1),
        ]
        dates = {
            "checkIn": check_in.isoformat(),
            "checkOut": (check_in + timedelta(days=nights)).isoformat(),
        }
        selection = {**self._selection(rooms, adults=4), **dates}
        with self._create_test_client() as client:
            preview = client.post(
                f"/properties/{self.pms_property.id}/bookings/preview",
                json=selection,
            )
        self.assertEqual(preview.status_code, 200, preview.text)
        body = self._booking_request(
            rooms,
            preview.json()["price"]["total"],
            preview.json()["payment"]["dueNow"],
            adults=4,
            **dates,
        )
        body["holder"]["email"] = email
        return body

    def test_unpaid_room_nights_kept_by_ip_address(self):
        # Booking after booking, one address cannot keep the whole property
        # without paying: what it keeps counts, not only what it made in the
        # period
        guest = ("203.0.113.9", 50000)
        first = self._create(
            self._whole_property_body(self.check_in, 30, "guest1@example.com"),
            key="key-1",
            client_address=guest,
        )
        self.assertEqual(first.status_code, 201, first.text)
        self._make_older(self._booking(first), 61)
        later = self.check_in + timedelta(days=30)

        second = self._create(
            self._whole_property_body(later, 30, "guest2@example.com"),
            key="key-2",
            client_address=guest,
        )

        retry_after = self._assert_too_many(second)
        # Free again when the first stay ends, not when it leaves the period
        self.assertGreater(retry_after, 30 * 24 * 3600)
        response = self._create(
            self._whole_property_body(later, 30, "guest3@example.com"),
            key="key-3",
            client_address=("198.51.100.20", 50000),
        )
        self.assertEqual(response.status_code, 201, response.text)

    def test_unpaid_room_nights_kept_by_email(self):
        first = self._create(
            self._whole_property_body(self.check_in, 30, "lucia@example.com"),
            key="key-1",
            client_address=("203.0.113.1", 50000),
        )
        self.assertEqual(first.status_code, 201, first.text)
        body = self._whole_property_body(
            self.check_in + timedelta(days=30), 30, "Lucia+again@example.com"
        )
        another_address = ("203.0.113.2", 50000)

        self._assert_too_many(
            self._create(body, key="key-2", client_address=another_address)
        )

        # Rooms the property released keep nothing
        self._booking(first).folio_id.reservation_ids.with_context(
            modified=True
        ).action_cancel()
        response = self._create(body, key="key-2", client_address=another_address)
        self.assertEqual(response.status_code, 201, response.text)

    def test_unpaid_bookings_expired_holds_lock_nobody_out(self):
        # A hold that ran out keeps nothing: not the guest who comes back after
        # a failed payment, nor anybody else, paying or not
        self.pms_property.booking_engine_quota_per_property = 2
        self.pms_property.booking_engine_quota_per_email = 1

        def hold(number, days=0):
            check_in = self.check_in + timedelta(days=days)
            body = self._booking_request(
                [(self._non_refundable_double(), 1)],
                186.0,
                186.0,
                checkIn=check_in.isoformat(),
                checkOut=(check_in + timedelta(days=2)).isoformat(),
            )
            body["holder"]["email"] = f"guest{number}@example.com"
            return self._create(
                body,
                key=f"key-{number}-{days}",
                client_address=(f"203.0.113.{number}", 50000),
            )

        holds = self.env["pms.booking.engine.booking"]
        for number in (1, 2):
            response = hold(number)
            self.assertEqual(response.status_code, 201, response.text)
            holds |= self._booking(response)
        self._assert_too_many(hold(3, days=3))
        holds.write({"expires_at": fields.Datetime.now() - timedelta(minutes=1)})
        self.env["pms.booking.engine.booking"]._cron_expire_holds()
        self.assertEqual(set(holds.mapped("state")), {"expired"})

        response = hold(3, days=3)
        self.assertEqual(response.status_code, 201, response.text)
        response = hold(1, days=6)
        self.assertEqual(response.status_code, 201, response.text)
        # Two live holds again: the limit of the property still holds
        self._assert_too_many(hold(4, days=9))

    def test_unpaid_bookings_limits_are_checked(self):
        with self.assertRaises(ValidationError):
            self.pms_property.booking_engine_quota_minutes = 0
        # Every booking of the period is read: a day at most
        with self.assertRaises(ValidationError):
            self.pms_property.booking_engine_quota_minutes = 1441
        self.pms_property.booking_engine_quota_minutes = 1440
        # Any booking fits alone: 5 rooms by 30 nights
        with self.assertRaises(ValidationError):
            self.pms_property.booking_engine_quota_room_nights = 149
        self.pms_property.booking_engine_quota_room_nights = 0
        with self.assertRaises(ValidationError):
            self.pms_property.booking_engine_quota_per_ip = -1

    def test_create_with_payment_holds_until_paid(self):
        response = self._create(
            self._booking_request([(self._non_refundable_double(), 1)], 186.0, 186.0)
        )

        self.assertEqual(response.status_code, 201, response.text)
        data = response.json()
        self.assertEqual(data["nextAction"], REDIRECT)
        self.assertEqual(data["booking"]["status"], "pendingPayment")
        self.assertTrue(data["booking"]["expiresAt"])
        # A retry could pay it with the methods of the property
        self.assertEqual(data["booking"]["payment"]["availableMethods"], ["card"])
        booking = self._booking(response)
        self.assertEqual(booking.folio_id.reservation_ids.state, "draft")
        transaction = booking.transaction_ids
        self.assertEqual(transaction.amount, 186.0)
        self.assertEqual(transaction.folio_ids, booking.folio_id)
        self.assertLessEqual(len(transaction.reference), 12)
        self.assertTrue(transaction.reference[:4].isdigit())

        pending = self._get(data["booking"]["id"], data["accessToken"]).json()
        self.assertEqual(pending["payment"]["lastAttempt"], {"status": "pending"})
        self.assertEqual(pending["payment"]["paid"], 0.0)
        self.assertEqual(pending["payment"]["availableMethods"], ["card"])

        transaction._set_done()
        # The test provider has no payment method in accounting: the payment
        # itself is checked with a real gateway, in its bridge module
        with patch.object(
            type(self.env["payment.transaction"]),
            "_create_payment",
            lambda tx: self.env["account.payment"],
        ):
            transaction._finalize_post_processing()

        self.assertEqual(booking.state, "confirmed")
        reservation = booking.folio_id.reservation_ids
        self.assertEqual(reservation.state, "confirm")
        self.assertTrue(
            reservation.service_ids.filtered(lambda s: s.product_id.is_tourist_tax)
        )
        confirmed = self._get(data["booking"]["id"], data["accessToken"]).json()
        self.assertEqual(confirmed["status"], "confirmed")
        self.assertIsNone(confirmed["expiresAt"])
        self.assertEqual(
            confirmed["payment"],
            {
                "paid": 186.0,
                "later": [],
                "atProperty": 0.0,
                "method": "card",
                "card": None,
                "lastAttempt": None,
                "availableMethods": [],
            },
        )

    def test_get_booking_needs_its_token(self):
        response = self._create(
            self._booking_request([(self._flexible_double(), 1)], 206.0, 0.0)
        )
        booking_id = response.json()["booking"]["id"]

        self.assertEqual(self._get(booking_id, "wrong").status_code, 404)
        self.assertEqual(self._get("bk_unknown", "wrong").status_code, 404)
        data = self._get(booking_id, response.json()["accessToken"]).json()
        self.assertEqual(data["holder"]["firstName"], "Lucía")
        self.assertEqual(data["property"]["name"], self.pms_property.name)
        self.assertEqual(data["price"]["total"], 206.0)

    def test_expired_hold_is_released_without_penalty(self):
        response = self._create(
            self._booking_request([(self._non_refundable_double(), 1)], 186.0, 186.0)
        )
        booking = self._booking(response)
        booking.expires_at = fields.Datetime.now() - timedelta(minutes=1)

        self.env["pms.booking.engine.booking"]._cron_expire_holds()

        self.assertEqual(booking.state, "expired")
        reservation = booking.folio_id.reservation_ids
        self.assertEqual(reservation.state, "cancel")
        self.assertFalse(reservation.service_ids.filtered("is_cancel_penalty"))
        data = self._get(
            response.json()["booking"]["id"], response.json()["accessToken"]
        ).json()
        self.assertEqual(data["status"], "expired")
        self.assertIsNone(data["expiresAt"])
        self.assertEqual(data["payment"]["availableMethods"], [])

    def test_payment_in_progress_keeps_the_hold(self):
        response = self._create(
            self._booking_request([(self._non_refundable_double(), 1)], 186.0, 186.0)
        )
        booking = self._booking(response)
        booking.expires_at = fields.Datetime.now() - timedelta(minutes=1)
        booking.transaction_ids._set_pending()

        self.env["pms.booking.engine.booking"]._cron_expire_holds()

        self.assertEqual(booking.state, "pending_payment")

    def test_retry_payment(self):
        response = self._create(
            self._booking_request([(self._non_refundable_double(), 1)], 186.0, 186.0)
        )
        data = response.json()
        booking = self._booking(response)
        booking.transaction_ids._set_error("Denied")
        failed = self._get(data["booking"]["id"], data["accessToken"]).json()
        self.assertEqual(failed["payment"]["lastAttempt"], {"status": "failed"})

        with self._create_test_client() as client:
            retry = client.post(
                f"/bookings/{data['booking']['id']}/payments",
                json={"paymentMethod": "card", "returnUrl": RETURN_URL},
                headers={
                    "Authorization": f"Bearer {data['accessToken']}",
                    "Idempotency-Key": "retry-1",
                },
            )

        self.assertEqual(retry.status_code, 201, retry.text)
        self.assertEqual(retry.json()["nextAction"], REDIRECT)
        self.assertEqual(len(booking.transaction_ids), 2)
        self.assertNotEqual(*booking.transaction_ids.mapped("reference"))

        booking.state = "expired"
        with self._create_test_client() as client:
            refused = client.post(
                f"/bookings/{data['booking']['id']}/payments",
                json={"paymentMethod": "card", "returnUrl": RETURN_URL},
                headers={
                    "Authorization": f"Bearer {data['accessToken']}",
                    "Idempotency-Key": "retry-2",
                },
            )
        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertEqual(refused.json()["bookingStatus"], "expired")

    def test_payment_return_redirects_to_the_engine(self):
        response = self._create(
            self._booking_request([(self._non_refundable_double(), 1)], 186.0, 186.0)
        )
        booking_id = response.json()["booking"]["id"]

        with self._create_test_client() as client:
            back = client.get(
                f"/bookings/{booking_id}/payment-return",
                params={"result": "ko"},
                follow_redirects=False,
            )

        self.assertEqual(back.status_code, 303, back.text)
        location = urlsplit(back.headers["location"])
        self.assertEqual(
            f"{location.scheme}://{location.netloc}{location.path}", RETURN_URL
        )
        self.assertEqual(
            parse_qs(location.query), {"bookingId": [booking_id], "payment": ["ko"]}
        )
