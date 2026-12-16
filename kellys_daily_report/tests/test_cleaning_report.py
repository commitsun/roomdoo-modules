import datetime

from odoo.tests import tagged

from odoo.addons.pms.tests.common import TestPms


@tagged("post_install", "-at_install")
class TestCleaningReport(TestPms):
    """The wizard lists the rooms to clean on a date, each one with how to
    clean it, and prints them."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        room_type = cls.env["pms.room.type"].create(
            {
                "pms_property_ids": [cls.pms_property1.id],
                "name": "Cleaning report",
                "default_code": "CLR",
                "class_id": cls.room_type_class1.id,
                "list_price": 50,
            }
        )
        cls.rooms = cls.env["pms.room"].create(
            [
                {
                    "pms_property_id": cls.pms_property1.id,
                    "name": name,
                    "room_type_id": room_type.id,
                    "capacity": 2,
                }
                for name in ("Leaving", "Staying", "Arriving")
            ]
        )
        cls.channel = cls.env["pms.sale.channel"].create(
            {"name": "Door", "channel_type": "direct"}
        )
        cls.day = datetime.date.today() + datetime.timedelta(days=10)
        for room, checkin, checkout in (
            (cls.rooms[0], -2, 0),
            (cls.rooms[1], -1, 1),
            (cls.rooms[2], 0, 2),
        ):
            cls.env["pms.reservation"].create(
                {
                    "pms_property_id": cls.pms_property1.id,
                    "checkin": cls.day + datetime.timedelta(days=checkin),
                    "checkout": cls.day + datetime.timedelta(days=checkout),
                    "adults": 1,
                    "room_type_id": room_type.id,
                    "preferred_room_id": room.id,
                    "partner_name": f"{room.name} Guest",
                    "sale_channel_origin_id": cls.channel.id,
                }
            )

    def _cleaning_rooms(self):
        wizard = self.env["kellysreport"].create(
            {"pms_property_id": self.pms_property1.id, "date_start": self.day}
        )
        wizard.calculate_report()
        return wizard.habitaciones

    def test_rooms_get_how_to_clean_them(self):
        """A departure is cleaned as an exit, a stay as a client and an
        arrival is checked."""
        rooms = self._cleaning_rooms()
        self.assertEqual(
            {room.habitacion: room.tipo for room in rooms},
            {"Leaving": "1", "Staying": "2", "Arriving": "3"},
        )
        leaving = rooms.filtered(lambda room: room.habitacion == "Leaving")
        self.assertEqual(leaving.checkin, "no prevista")
        staying = rooms.filtered(lambda room: room.habitacion == "Staying")
        self.assertEqual(staying.checkin, str(self.day - datetime.timedelta(days=1)))

    def test_report_prints_every_room(self):
        rooms = self._cleaning_rooms()
        html = (
            self.env["ir.actions.report"]
            ._render_qweb_html("kellys_daily_report.report_kellysrooms", rooms.ids)[0]
            .decode()
        )
        for text in ("Leaving", "SALIDA", "Staying", "CLIENTE", "Arriving", "REVISAR"):
            self.assertIn(text, html)
        self.assertIn("Habitaciones:", html)
