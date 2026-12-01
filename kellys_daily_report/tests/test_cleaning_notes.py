# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import datetime

from odoo.tests import tagged

from odoo.addons.pms.tests.common import TestPms


@tagged("post_install", "-at_install")
class TestCleaningNotes(TestPms):
    """The notes of the cleaning report carry what housekeeping needs to
    prepare the room: who stays, the extras and the internal notes."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        room_type = cls.env["pms.room.type"].create(
            {
                "pms_property_ids": [cls.pms_property1.id],
                "name": "Cleaning notes",
                "default_code": "CLN",
                "class_id": cls.room_type_class1.id,
                "list_price": 50,
            }
        )
        cls.env["pms.room"].create(
            {
                "pms_property_id": cls.pms_property1.id,
                "name": "Room C1",
                "room_type_id": room_type.id,
                "capacity": 3,
            }
        )
        channel = cls.env["pms.sale.channel"].create(
            {"name": "Door", "channel_type": "direct"}
        )
        cls.cot = cls.env["product.product"].create({"name": "Cot", "list_price": 10})
        checkin = datetime.date.today() + datetime.timedelta(days=10)
        cls.reservation = cls.env["pms.reservation"].create(
            {
                "pms_property_id": cls.pms_property1.id,
                "checkin": checkin,
                "checkout": checkin + datetime.timedelta(days=2),
                "adults": 2,
                "children": 1,
                "room_type_id": room_type.id,
                "partner_name": "Ana Guest",
                "sale_channel_origin_id": channel.id,
            }
        )

    def _notes(self):
        return self.env["kellysreport"]._get_reservation_cleaning_notes(
            self.reservation
        )

    def test_notes_show_who_stays(self):
        self.assertEqual(self._notes(), "(🧑 2 / 👶 1) Ana Guest")

    def test_notes_show_extras_once(self):
        for _i in range(2):
            self.env["pms.service"].create(
                {"reservation_id": self.reservation.id, "product_id": self.cot.id}
            )
        self.assertEqual(self._notes(), "(🧑 2 / 👶 1) Ana Guest. Extras: Cot")

    def test_notes_show_internal_notes_in_one_line(self):
        self.reservation.folio_id.internal_comment = "Late arrival\n  quiet room"
        self.assertEqual(
            self._notes(),
            "(🧑 2 / 👶 1) Ana Guest. Notes: Late arrival quiet room",
        )
