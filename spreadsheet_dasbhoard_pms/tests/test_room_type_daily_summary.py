import datetime

from odoo import fields
from odoo.tests import tagged

from odoo.addons.pms.tests.common import TestPms

AGGREGATES = [
    "rooms_sold:sum",
    "total_revenue:sum",
    "number_of_rooms:sum",
    "adr:sum",
    "occupancy:sum",
]


def _by_field_name(groups):
    return [
        {key.split(":")[0]: value for key, value in group.items()} for group in groups
    ]


@tagged("post_install", "-at_install")
class TestRoomTypeDailySummary(TestPms):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tax_group = cls.env["account.tax.group"].create(
            {
                "name": "VAT 10%",
                "company_id": cls.company1.id,
                "country_id": cls.env.ref("base.es").id,
            }
        )
        cls.tax_included = cls._create_tax("Room VAT 10% included", True)
        cls.tax_excluded = cls._create_tax("Room VAT 10% excluded", False)
        cls.room_type = cls.env["pms.room.type"].create(
            {
                "pms_property_ids": [cls.pms_property1.id],
                "name": "Double Summary",
                "default_code": "DBL_SUM",
                "class_id": cls.room_type_class1.id,
                "list_price": 110,
            }
        )
        cls.room_type.product_id.taxes_id = cls.tax_included
        cls.rooms = cls.env["pms.room"].create(
            [
                {
                    "pms_property_id": cls.pms_property1.id,
                    "name": f"Summary {number}",
                    "short_name": f"SM{number}",
                    "room_type_id": cls.room_type.id,
                    "capacity": 2,
                }
                for number in range(1, 5)
            ]
        )
        cls.partner = cls.env["res.partner"].create({"name": "Summary Guest"})
        cls.sale_channel = cls.env["pms.sale.channel"].create(
            {"name": "Direct Summary", "channel_type": "direct"}
        )
        cls.other_channel = cls.env["pms.sale.channel"].create(
            {"name": "Phone Summary", "channel_type": "direct"}
        )
        cls.closure_reason = cls.env["room.closure.reason"].create(
            {"name": "Maintenance", "description": "Room under maintenance"}
        )
        cls.day = fields.Date.today()

    @classmethod
    def _create_tax(cls, name, price_include):
        return cls.env["account.tax"].create(
            {
                "name": name,
                "amount": 10,
                "amount_type": "percent",
                "type_tax_use": "sale",
                "price_include_override": (
                    "tax_included" if price_include else "tax_excluded"
                ),
                "tax_group_id": cls.tax_group.id,
                "company_id": cls.company1.id,
                "country_id": cls.env.ref("base.es").id,
            }
        )

    def _create_reservation(self, room, reservation_type="normal", sale_channel=None):
        vals = {
            "pms_property_id": self.pms_property1.id,
            "checkin": self.day,
            "checkout": self.day + datetime.timedelta(days=1),
            "adults": 1,
            "room_type_id": self.room_type.id,
            "preferred_room_id": room.id,
            "partner_id": self.partner.id,
            "sale_channel_origin_id": (sale_channel or self.sale_channel).id,
            "reservation_type": reservation_type,
        }
        if reservation_type == "out":
            vals["closure_reason_id"] = self.closure_reason.id
        return self.env["pms.reservation"].create(vals)

    def _domain(self, domain):
        return [
            ("pms_property_id", "=", self.pms_property1.id),
            ("day", "=", self.day),
            *domain,
        ]

    def _grouping_sets(self, grouping_sets, domain=()):
        """The groups as the pivots of the dashboards read them."""
        self.env.flush_all()
        groups_list = self.env[
            "hotel.room.type.daily.summary"
        ].formatted_read_grouping_sets(self._domain(domain), grouping_sets, AGGREGATES)
        return [_by_field_name(groups) for groups in groups_list]

    def _groups(self, groupby, domain=()):
        """The groups as the pivots and the charts of the dashboards read
        them, which must agree."""
        [groups] = self._grouping_sets([groupby], domain)
        chart_groups = self.env["hotel.room.type.daily.summary"].formatted_read_group(
            self._domain(domain), groupby, AGGREGATES
        )
        self.assertEqual(_by_field_name(chart_groups), groups)
        return groups

    def _summary(self, domain=()):
        [summary] = self._groups(["pms_property_id"], domain)
        return summary

    def _by_channel(self, groups):
        return {
            group["sale_channel_id"] and group["sale_channel_id"][0]: group
            for group in groups
        }

    def test_out_of_service_and_staff_are_not_sold(self):
        """Blocked and staff rooms are neither sold rooms nor revenue, so they
        must not raise the occupancy nor drag the ADR down."""
        self._create_reservation(self.rooms[0])
        self._create_reservation(self.rooms[1], "out")
        self._create_reservation(self.rooms[2], "staff")
        summary = self._summary()
        self.assertEqual(summary["number_of_rooms"], 4)
        self.assertEqual(summary["rooms_sold"], 1)
        self.assertAlmostEqual(summary["occupancy"], 25.0)
        self.assertAlmostEqual(summary["adr"], 100.0)

    def test_revenue_excludes_price_included_tax(self):
        reservation = self._create_reservation(self.rooms[0])
        self.assertAlmostEqual(reservation.price_total, 110.0)
        self.assertAlmostEqual(self._summary()["total_revenue"], 100.0)

    def test_revenue_keeps_price_when_tax_is_excluded(self):
        self.room_type.product_id.taxes_id = self.tax_excluded
        reservation = self._create_reservation(self.rooms[0])
        self.assertAlmostEqual(reservation.price_subtotal, 110.0)
        self.assertAlmostEqual(self._summary()["total_revenue"], 110.0)

    def test_revenue_applies_line_discount(self):
        reservation = self._create_reservation(self.rooms[0])
        reservation.reservation_line_ids.discount = 50
        self.assertAlmostEqual(self._summary()["total_revenue"], 50.0)

    def test_cancelled_reservation_is_not_sold(self):
        reservation = self._create_reservation(self.rooms[0])
        reservation.action_cancel()
        summary = self._summary()
        self.assertEqual(summary["rooms_sold"], 0)
        self.assertAlmostEqual(summary["total_revenue"], 0.0)

    def _set_revenue_with_taxes(self, value):
        self.env["ir.config_parameter"].sudo().set_param(
            "spreadsheet_dasbhoard_pms.revenue_with_taxes", value
        )

    def test_revenue_with_taxes_keeps_price_included_tax(self):
        """An instance can ask for the revenue with the taxes included in
        the price, as the dashboards showed it before they were untaxed."""
        self._set_revenue_with_taxes(True)
        self._create_reservation(self.rooms[0])
        summary = self._summary()
        self.assertAlmostEqual(summary["total_revenue"], 110.0)
        self.assertAlmostEqual(summary["adr"], 110.0)

    def test_revenue_with_taxes_counts_only_sold_rooms(self):
        self._set_revenue_with_taxes(True)
        self._create_reservation(self.rooms[0])
        self._create_reservation(self.rooms[1], "out")
        self._create_reservation(self.rooms[2], "staff")
        summary = self._summary()
        self.assertEqual(summary["rooms_sold"], 1)
        self.assertAlmostEqual(summary["adr"], 110.0)

    def test_revenue_with_taxes_applies_line_discount(self):
        self._set_revenue_with_taxes(True)
        reservation = self._create_reservation(self.rooms[0])
        reservation.reservation_line_ids.discount = 50
        self.assertAlmostEqual(self._summary()["total_revenue"], 55.0)

    def test_revenue_without_taxes_once_the_parameter_is_removed(self):
        """Removing the parameter, as unticking a setting does, goes back
        to the untaxed revenue without updating the module."""
        self._set_revenue_with_taxes(True)
        self._set_revenue_with_taxes(False)
        self._create_reservation(self.rooms[0])
        self.assertAlmostEqual(self._summary()["total_revenue"], 100.0)

    def test_every_channel_counts_all_the_rooms(self):
        """Rooms available are not sold through any channel: grouped by
        channel, each one is measured against all the rooms of the hotel."""
        self._create_reservation(self.rooms[0])
        self._create_reservation(self.rooms[1])
        self._create_reservation(self.rooms[2], sale_channel=self.other_channel)
        groups = self._by_channel(self._groups(["sale_channel_id"]))
        self.assertEqual(set(groups), {self.sale_channel.id, self.other_channel.id})
        direct = groups[self.sale_channel.id]
        self.assertEqual(direct["number_of_rooms"], 4)
        self.assertEqual(direct["rooms_sold"], 2)
        self.assertAlmostEqual(direct["occupancy"], 50.0)
        self.assertAlmostEqual(direct["adr"], 100.0)
        other = groups[self.other_channel.id]
        self.assertEqual(other["number_of_rooms"], 4)
        self.assertEqual(other["rooms_sold"], 1)
        self.assertAlmostEqual(other["occupancy"], 25.0)

    def test_channel_filter_keeps_all_the_rooms(self):
        """The channel filter of the dashboards narrows the rooms sold, not
        the rooms available."""
        self._create_reservation(self.rooms[0])
        self._create_reservation(self.rooms[1], sale_channel=self.other_channel)
        summary = self._summary([("sale_channel_id", "in", [self.other_channel.id])])
        self.assertEqual(summary["number_of_rooms"], 4)
        self.assertEqual(summary["rooms_sold"], 1)
        self.assertAlmostEqual(summary["occupancy"], 25.0)
        self.assertAlmostEqual(summary["adr"], 100.0)

    def test_pivot_totals_and_channels_in_one_read(self):
        """A pivot reads its total and its channel columns at once: the total
        adds up every channel, and each channel still counts all the rooms."""
        self._create_reservation(self.rooms[0])
        self._create_reservation(self.rooms[1], sale_channel=self.other_channel)
        [total], channel_groups = self._grouping_sets([[], ["sale_channel_id"]])
        self.assertEqual(total["number_of_rooms"], 4)
        self.assertEqual(total["rooms_sold"], 2)
        self.assertAlmostEqual(total["occupancy"], 50.0)
        groups = self._by_channel(channel_groups)
        self.assertEqual(set(groups), {self.sale_channel.id, self.other_channel.id})
        for group in groups.values():
            self.assertEqual(group["number_of_rooms"], 4)
            self.assertAlmostEqual(group["occupancy"], 25.0)
