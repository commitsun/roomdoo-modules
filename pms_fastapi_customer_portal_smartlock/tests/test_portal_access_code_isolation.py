import datetime
import hashlib

import pytz

from .common import PIN, CommonTestPortalAccessCodes, utc_iso

OTHER_PIN = "918273"
THIRD_PIN = "551177"


class TestPortalAccessCodeIsolation(CommonTestPortalAccessCodes):
    """A token reveals the codes of its own folio only, logs exactly what it
    returns, and a rejected request changes nothing."""

    def _snapshot(self):
        """Hash of the stored access logs and lock codes."""
        self.env.flush_all()
        digest = hashlib.sha256()
        for query in (
            "SELECT * FROM lock_code_access_log ORDER BY id",
            "SELECT * FROM lock_code ORDER BY id",
        ):
            self.env.cr.execute(query)
            digest.update(repr(self.env.cr.fetchall()).encode())
        return digest.hexdigest()

    def _stay(self, offset):
        folio = self._create_folio([(self.double, offset, 2, 1, 0)])
        self._complete_checkin(folio.reservation_ids)
        return folio

    def test_token_reveals_its_own_folio_only(self):
        """Two folios of the same partner in the same room, other nights."""
        folio_a, folio_b = self._stay(3), self._stay(6)
        res_a, res_b = folio_a.reservation_ids, folio_b.reservation_ids
        room = res_a.preferred_room_id
        res_b.preferred_room_id = room
        self.assertEqual(folio_a.partner_id, folio_b.partner_id)
        code_a = self._create_code(res_a)
        code_b = self._create_code(res_b, pin=OTHER_PIN, room=room)

        response = self._request(
            "POST", self._url(folio_a.access_token, "access-codes/reveal")
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn(OTHER_PIN, response.text)
        self.assertEqual(
            response.json()["items"],
            [
                {
                    "reservationId": res_a.id,
                    "roomId": room.id,
                    "pin": PIN,
                    "confirmKey": "#",
                }
            ],
        )
        self.assertEqual(self._access_logs().lock_code_id, code_a)
        self.assertEqual(
            [item["reservationId"] for item in self._get_access_codes(folio_a)],
            [res_a.id],
        )
        self.assertEqual([i["pin"] for i in self._reveal(folio_b)], [OTHER_PIN])
        self.assertEqual(
            sorted(log.lock_code_id.id for log in self._access_logs()),
            sorted([code_a.id, code_b.id]),
        )

    def test_rejected_requests_change_nothing_and_carry_no_pin(self):
        folio = self._stay(3)
        self._create_code(folio.reservation_ids)
        quotation = self._stay(6)
        self._create_code(quotation.reservation_ids, pin=OTHER_PIN)
        quotation.write({"state": "draft"})
        token = folio.access_token
        before = self._snapshot()
        reveal = "access-codes/reveal"
        requests = [
            ("GET", self._url(token, reveal), 405),
            ("PATCH", self._url(token, reveal), 405),
            ("PUT", self._url(token, reveal), 405),
            ("DELETE", self._url(token, reveal), 405),
            ("POST", self._url(token), 405),
            ("POST", self._url(f"{token}x", reveal), 404),
            ("POST", self._url(token[:-1], reveal), 404),
            ("POST", self._url(token.upper(), reveal), 404),
            ("POST", self._url("%20", reveal), 404),
            ("POST", self._url(quotation.access_token, reveal), 404),
            ("GET", self._url(quotation.access_token), 404),
        ]
        for method, path, expected in requests:
            with self.subTest(method=method, path=path):
                response = self._request(method, path)

                self.assertEqual(response.status_code, expected, response.text)
                self.assertNotIn(PIN, response.text)
                self.assertNotIn(OTHER_PIN, response.text)
        self.assertFalse(self._access_logs())
        self.assertEqual(self._snapshot(), before)

    def test_cancelled_folio_reveals_and_logs_nothing(self):
        folio = self._create_folio([(self.double, 3, 2, 1, 0)])
        folio.action_cancel()
        self.assertEqual(folio.state, "cancel")
        # A completed guest and an active code, as left until the vendor
        # revokes the code.
        self._complete_checkin(folio.reservation_ids)
        self._create_code(folio.reservation_ids)
        before = self._snapshot()

        self.assertEqual(self._get_access_codes(folio), [])
        self.assertEqual(self._reveal(folio), [])
        self.assertFalse(self._access_logs())
        self.assertEqual(self._snapshot(), before)

    def test_reveal_logs_exactly_the_returned_codes(self):
        folio = self._create_folio(
            [
                (self.double, 3, 2, 1, 0),
                (self.double, 3, 2, 1, 0),
                (self.single, 3, 2, 1, 0),
            ]
        )
        first, second, third = folio.reservation_ids.sorted("id")
        for reservation in (first, second, third):
            self._complete_checkin(reservation)
        other_room = (
            self.rooms.filtered(lambda room: room.room_type_id == self.double)
            - first.preferred_room_id
            - second.preferred_room_id
        )[:1]
        # A room change: two active codes of the same reservation.
        moved_from = self._create_code(first)
        moved_to = self._create_code(first, room=other_room, pin=THIRD_PIN)
        # Active without a PIN, an archived active one, a scheduled one.
        self._create_code(second, pin=False)
        self._create_code(second, pin=OTHER_PIN).active = False
        self._create_code(third, "scheduled", pin=OTHER_PIN)

        items = self._reveal(folio)

        self.assertEqual(
            sorted((i["reservationId"], i["roomId"], i["pin"]) for i in items),
            sorted(
                [
                    (first.id, moved_from.room_id.id, PIN),
                    (first.id, other_room.id, THIRD_PIN),
                ]
            ),
        )
        logs = self._access_logs()
        self.assertEqual(len(logs), 2)
        self.assertEqual(
            sorted(log.lock_code_id.id for log in logs),
            sorted([moved_from.id, moved_to.id]),
        )
        self.assertEqual(logs.user_id, self.portal_user)

    def test_dates_are_utc_whatever_the_portal_user_timezone(self):
        self.property.tz = "Europe/Madrid"
        self.portal_user.tz = "Asia/Tokyo"
        folio = self._stay(3)
        reservation = folio.reservation_ids
        reservation.arrival_hour = "14:00"
        arrival = (
            pytz.timezone("Europe/Madrid")
            .localize(datetime.datetime.combine(reservation.checkin, datetime.time(14)))
            .astimezone(pytz.utc)
            .replace(tzinfo=None)
        )

        no_code = self._get_access_codes(folio)

        self.assertEqual(no_code[0]["status"], "scheduled")
        self.assertEqual(no_code[0]["activatesAt"], utc_iso(arrival))
        self.assertIsNone(no_code[0]["validUntil"])
        code = self._create_code(reservation, "scheduled")
        items = self._get_access_codes(folio)
        self.assertEqual(items[0]["activatesAt"], utc_iso(code.date_from))
        self.assertEqual(items[0]["validUntil"], utc_iso(code.date_to))
