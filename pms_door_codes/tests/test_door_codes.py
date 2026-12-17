import calendar
from datetime import date, datetime

from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase

# A Wednesday, and the Mondays of its week and of the next one.
WEDNESDAY = date(2026, 12, 16)
MONDAY = date(2026, 12, 14)
NEXT_MONDAY = date(2026, 12, 21)


class TestDoorCodes(TransactionCase):
    """A door code is four digits of the epoch seconds of the first day of
    its period, shifted by the property seed, between the property prefix
    and suffix. The period is the week (from Monday) or the day."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.pms_property = cls.env.ref("pms.main_pms_property")
        cls.pms_property.write(
            {
                "seed_code": 1234,
                "chararters_precode": "A",
                "chararters_postcode": "#",
                "code_period": "7",
            }
        )
        cls.reservation = cls.env["pms.reservation"]

    def _expected_code(self, day):
        seconds = calendar.timegm(datetime(day.year, day.month, day.day).timetuple())
        return "A" + repr(float(seconds) + 1234 * 100)[4:8] + "#"

    def test_weekly_code_is_the_one_of_the_monday(self):
        code = self.reservation.doorcode4(WEDNESDAY, self.pms_property)
        self.assertEqual(code, self._expected_code(MONDAY))
        sunday = date(2026, 12, 20)
        self.assertEqual(self.reservation.doorcode4(sunday, self.pms_property), code)

    def test_daily_code_changes_every_day(self):
        self.pms_property.code_period = "1"
        thursday = date(2026, 12, 17)
        code = self.reservation.doorcode4(WEDNESDAY, self.pms_property)
        self.assertEqual(code, self._expected_code(WEDNESDAY))
        self.assertEqual(
            self.reservation.doorcode4(thursday, self.pms_property),
            self._expected_code(thursday),
        )

    def test_weekly_text_announces_the_monday_change(self):
        text = self.reservation.door_codes_text(
            WEDNESDAY, date(2026, 12, 23), self.pms_property
        )
        self.assertIn(self._expected_code(MONDAY), text)
        self.assertIn("It will change on monday 21-12-2026", text)
        self.assertIn(self._expected_code(NEXT_MONDAY), text)
        self.assertEqual(text.count("It will change"), 1)

    def test_weekly_text_leaving_on_monday_announces_no_change(self):
        """The guest leaves on the Monday the code changes: it is not
        announced, as the code of the new week is never used."""
        text = self.reservation.door_codes_text(
            WEDNESDAY, NEXT_MONDAY, self.pms_property
        )
        self.assertIn(self._expected_code(MONDAY), text)
        self.assertNotIn("It will change", text)

    def test_daily_text_lists_each_night(self):
        self.pms_property.code_period = "1"
        text = self.reservation.door_codes_text(
            WEDNESDAY, date(2026, 12, 19), self.pms_property
        )
        self.assertIn("It will change on 17-12-2026", text)
        self.assertIn("It will change on 18-12-2026", text)
        self.assertNotIn("19-12-2026", text)
        self.assertIn(self._expected_code(date(2026, 12, 18)), text)

    def test_plain_text_is_a_single_line(self):
        reservation = self.reservation.new(
            {
                "pms_property_id": self.pms_property.id,
                "checkin": WEDNESDAY,
                "checkout": date(2026, 12, 23),
            }
        )
        self.assertEqual(
            reservation.door_codes_text_plain,
            f"Entry code: {self._expected_code(MONDAY)} - It will change on "
            f"monday 21-12-2026 to: {self._expected_code(NEXT_MONDAY)}",
        )

    def test_plain_text_without_dates(self):
        reservation = self.reservation.new({"pms_property_id": self.pms_property.id})
        self.assertEqual(reservation.door_codes_text_plain, "Información no disponible")

    def test_seed_over_9999_is_rejected(self):
        with self.assertRaises(ValidationError):
            self.pms_property.seed_code = 10000

    def test_wizard_lists_the_codes_of_each_property(self):
        wizard = self.env["door_code"].create(
            {
                "pms_property_ids": [(6, 0, self.pms_property.ids)],
                "date_start": WEDNESDAY,
                "date_end": date(2026, 12, 23),
            }
        )
        wizard.check_code()
        self.assertIn(self.pms_property.name, wizard.door_code)
        self.assertIn(self._expected_code(MONDAY), wizard.door_code)
        self.assertIn(self._expected_code(NEXT_MONDAY), wizard.door_code)
