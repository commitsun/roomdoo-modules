from odoo import fields

from .common import PIN, CommonTestPortalAccessCodes


class TestPortalAccessCodeReveal(CommonTestPortalAccessCodes):
    def setUp(self):
        super().setUp()
        self.folio = self._create_folio(
            [(self.double, 3, 2, 1, 0), (self.double, 3, 2, 1, 0)]
        )
        self.first, self.second = self.folio.reservation_ids.sorted("id")
        for reservation in (self.first, self.second):
            self._complete_checkin(reservation)

    def test_reveal_returns_the_active_codes_only(self):
        active = self._create_code(self.first)
        scheduled = self._create_code(self.second, "scheduled")
        before = fields.Datetime.now()

        items = self._reveal(self.folio)

        self.assertEqual(
            items,
            [
                {
                    "reservationId": self.first.id,
                    "roomId": active.room_id.id,
                    "pin": PIN,
                    "confirmKey": "#",
                }
            ],
        )
        logs = self._access_logs()
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs.lock_code_id, active)
        self.assertNotEqual(logs.lock_code_id, scheduled)
        self.assertEqual(logs.user_id, self.portal_user)
        self.assertGreaterEqual(logs.accessed_at, before)
        self.assertEqual(logs.reservation_id, self.first)

    def test_each_reveal_logs_each_returned_code(self):
        codes = self._create_code(self.first) | self._create_code(self.second)

        for _attempt in range(2):
            items = self._reveal(self.folio)

            self.assertEqual(
                [item["reservationId"] for item in items],
                [self.first.id, self.second.id],
            )
        # One log per code and reveal. A mapped() through lock_code_id would
        # drop the repeated codes: it returns their union.
        logs = self._access_logs()
        self.assertEqual(len(logs), 4)
        self.assertEqual(
            sorted(log.lock_code_id.id for log in logs), sorted(codes.ids * 2)
        )

    def test_reveal_without_active_code_logs_nothing(self):
        # A code waiting for its start, an unusable one, and a room whose code
        # is not created yet.
        self._create_code(self.first, "scheduled")
        self._create_code(self.second, "expired")
        third = self._create_folio([(self.single, 3, 2, 1, 0)])
        self._complete_checkin(third.reservation_ids)
        self.assertTrue(self._get_access_codes(third))

        for folio in (self.folio, third):
            self.assertEqual(self._reveal(folio), [])
        self.assertFalse(self._access_logs())

    def test_reveal_follows_the_completed_checkin_gate(self):
        """An active code is revealed for a reservation with a completed
        check-in only, and never once it is cancelled or done."""
        folio = self._create_folio(
            [
                (self.double, 10, 2, 1, 0),
                (self.double, 10, 2, 1, 0),
                (self.single, 10, 2, 1, 0),
                (self.single, 10, 2, 1, 0),
            ]
        )
        open_, without_checkin, cancelled, done = folio.reservation_ids.sorted("id")
        cancelled.action_cancel()
        done.write({"state": "done"})
        for reservation in (open_, cancelled, done):
            self._complete_checkin(reservation)
        codes = {
            reservation: self._create_code(reservation)
            for reservation in (open_, without_checkin, cancelled, done)
        }

        items = self._reveal(folio)

        self.assertEqual([item["reservationId"] for item in items], [open_.id])
        self.assertEqual(self._access_logs().lock_code_id, codes[open_])

    def test_confirm_key_is_empty_when_the_vendor_has_none(self):
        self.vendor.pin_confirm_key = False
        self._create_code(self.first)

        items = self._reveal(self.folio)

        self.assertEqual(items[0]["confirmKey"], "")

    def test_active_code_without_pin_is_not_revealed(self):
        self._create_code(self.first, pin=False)

        self.assertEqual(self._reveal(self.folio), [])
        self.assertFalse(self._access_logs())
