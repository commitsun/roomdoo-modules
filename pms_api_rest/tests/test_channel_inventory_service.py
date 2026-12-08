# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import datetime
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import MissingError, ValidationError
from odoo.tests import tagged

from odoo.addons.base_rest.controllers.main import _PseudoCollection
from odoo.addons.component.core import WorkContext
from odoo.addons.pms.tests.common import TestPms


@tagged("post_install", "-at_install")
class TestChannelInventoryService(TestPms):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.night = fields.Date.today() + datetime.timedelta(days=30)
        cls.pricelist_channel = cls.env["product.pricelist"].create(
            {
                "name": "Channel pricelist",
                "availability_plan_id": cls.availability_plan1.id,
                "is_pms_available": True,
            }
        )
        cls.property_channel = cls.env["pms.property"].create(
            {
                "name": "Channel property",
                "company_id": cls.company1.id,
                "default_pricelist_id": cls.pricelist_channel.id,
            }
        )
        cls.env.user.pms_property_ids = [(4, cls.property_channel.id)]
        cls.room_type_channel = cls.env["pms.room.type"].create(
            {
                "pms_property_ids": [(4, cls.property_channel.id)],
                "name": "Channel room type",
                "default_code": "CHNL",
                "class_id": cls.room_type_class1.id,
            }
        )
        cls.otas = cls.env["pms.sale.channel"].create(
            {"name": "OTAs", "channel_type": "indirect"}
        )
        cls.booking = cls.env["res.partner"].create(
            {
                "name": "Booking agency",
                "is_agency": True,
                "sale_channel_id": cls.otas.id,
                "property_product_pricelist": cls.pricelist_channel.id,
            }
        )

    def _service(self, usage="channel-inventory"):
        collection = _PseudoCollection("pms.services", self.env)
        work = WorkContext(
            model_name="rest.service.registration", collection=collection
        )
        return work.component(usage=usage)

    def _day(self, offset):
        return fields.Date.to_string(self.night + datetime.timedelta(days=offset))

    def _apply(self, **values):
        # The test agency stands for a Channex channel of the property.
        property_class = type(self.env["pms.property"])
        with patch.object(
            property_class,
            "_channel_inventory_agencies",
            lambda record: self.booking,
            create=True,
        ):
            self._apply_unpatched(**values)

    def _apply_unpatched(self, **values):
        change = self.env.datamodels["pms.channel.inventory.change"](partial=True)
        change.agencyId = self.booking.id
        change.roomTypeIds = [self.room_type_channel.id]
        change.dateFrom = self._day(0)
        change.dateTo = self._day(0)
        for name, value in values.items():
            setattr(change, name, value)
        changes = self.env.datamodels["pms.channel.inventory.changes"](partial=True)
        changes.pmsPropertyId = self.property_channel.id
        changes.changes = [change]
        self._service().apply_channel_inventory_changes(changes)

    def _rules(self):
        rules = self.env["pms.inventory.rule"].search(
            [("pms_property_id", "=", self.property_channel.id)],
            order="date_from",
        )
        return [
            (
                fields.Date.to_string(rule.date_from),
                fields.Date.to_string(rule.date_to),
                rule.agency_id,
                rule.sale_channel_id,
                rule.quota,
                rule.max_avail,
            )
            for rule in rules
        ]

    def _read(self, **values):
        param = self.env.datamodels["pms.channel.inventory.search.param"](partial=True)
        param.pmsPropertyId = self.property_channel.id
        param.dateFrom = self._day(0)
        param.dateTo = self._day(6)
        for name, value in values.items():
            setattr(param, name, value)
        return [
            (
                item.date,
                item.agencyId,
                item.saleChannelId,
                item.quota,
                item.maxAvailability,
            )
            for item in self._service().get_channel_inventory(param)
        ]

    # -- writing ---------------------------------------------------------------

    def test_closing_a_range_lays_down_one_rule(self):
        self._apply(dateTo=self._day(6), maxAvailability=0)

        rules = self._rules()

        self.assertEqual(
            rules,
            [(self._day(0), self._day(6), self.booking, self.otas.browse(), -1, 0)],
        )

    def test_opening_the_middle_of_a_closed_range_splits_it(self):
        self._apply(dateTo=self._day(6), maxAvailability=0)

        self._apply(dateFrom=self._day(2), dateTo=self._day(3), maxAvailability=-1)

        no_channel = self.otas.browse()
        self.assertEqual(
            self._rules(),
            [
                (self._day(0), self._day(1), self.booking, no_channel, -1, 0),
                (self._day(4), self._day(6), self.booking, no_channel, -1, 0),
            ],
        )

    def test_opening_the_whole_range_leaves_no_rule(self):
        self._apply(dateTo=self._day(6), maxAvailability=0)

        self._apply(dateTo=self._day(6), maxAvailability=-1)

        self.assertEqual(self._rules(), [])

    def test_nights_closed_one_by_one_end_in_one_rule(self):
        self._apply(dateFrom=self._day(0), dateTo=self._day(0), maxAvailability=0)

        self._apply(dateFrom=self._day(1), dateTo=self._day(1), maxAvailability=0)

        self.assertEqual(
            self._rules(),
            [(self._day(0), self._day(1), self.booking, self.otas.browse(), -1, 0)],
        )

    def test_opening_a_few_nights_of_a_long_closure_keeps_the_rest_closed(self):
        self._apply(dateTo=self._day(400), maxAvailability=0)

        self._apply(dateFrom=self._day(120), dateTo=self._day(126), maxAvailability=-1)

        no_channel = self.otas.browse()
        self.assertEqual(
            self._rules(),
            [
                (self._day(0), self._day(119), self.booking, no_channel, -1, 0),
                (self._day(127), self._day(400), self.booking, no_channel, -1, 0),
            ],
        )

    def test_a_change_for_several_room_types_gives_each_its_rules(self):
        other_room_type = self.env["pms.room.type"].create(
            {
                "pms_property_ids": [(4, self.property_channel.id)],
                "name": "Other channel room type",
                "default_code": "CHN2",
                "class_id": self.room_type_class1.id,
            }
        )

        self._apply(
            roomTypeIds=[self.room_type_channel.id, other_room_type.id],
            dateTo=self._day(2),
            maxAvailability=0,
        )

        rules = self.env["pms.inventory.rule"].search(
            [("pms_property_id", "=", self.property_channel.id)]
        )
        self.assertEqual(
            sorted(rules.mapped("room_type_id").ids),
            sorted([self.room_type_channel.id, other_room_type.id]),
        )

    def test_a_room_type_of_another_property_is_refused(self):
        other_property = self.env["pms.property"].create(
            {
                "name": "Other property",
                "company_id": self.company1.id,
                "default_pricelist_id": self.pricelist_channel.id,
            }
        )
        foreign_room_type = self.env["pms.room.type"].create(
            {
                "pms_property_ids": [(4, other_property.id)],
                "name": "Foreign room type",
                "default_code": "FRGN",
                "class_id": self.room_type_class1.id,
            }
        )

        with self.assertRaises(ValidationError):
            self._apply(roomTypeIds=[foreign_room_type.id], maxAvailability=0)

    def test_weekdays_without_nights_in_the_range_change_nothing(self):
        other_weekday = (self.night + datetime.timedelta(days=1)).isoweekday()

        self._apply(weekdays=[other_weekday], maxAvailability=0)

        self.assertEqual(self._rules(), [])

    def test_weekdays_only_change_those_nights(self):
        weekday = self.night.isoweekday()

        self._apply(dateTo=self._day(13), weekdays=[weekday], maxAvailability=0)

        no_channel = self.otas.browse()
        self.assertEqual(
            self._rules(),
            [
                (self._day(0), self._day(0), self.booking, no_channel, -1, 0),
                (self._day(7), self._day(7), self.booking, no_channel, -1, 0),
            ],
        )

    def test_changing_the_maximum_keeps_the_quota(self):
        self._apply(dateTo=self._day(6), quota=5)

        self._apply(dateFrom=self._day(3), dateTo=self._day(6), maxAvailability=2)

        no_channel = self.otas.browse()
        self.assertEqual(
            self._rules(),
            [
                (self._day(0), self._day(2), self.booking, no_channel, 5, -1),
                (self._day(3), self._day(6), self.booking, no_channel, 5, 2),
            ],
        )

    def test_a_change_that_changes_nothing_keeps_the_rules(self):
        self._apply(dateTo=self._day(6), maxAvailability=0)
        rule = self.env["pms.inventory.rule"].search(
            [("pms_property_id", "=", self.property_channel.id)]
        )

        self._apply(dateFrom=self._day(2), dateTo=self._day(3), maxAvailability=0)

        self.assertTrue(rule.exists())

    def test_a_sale_channel_change_writes_a_sale_channel_rule(self):
        self._apply(agencyId=None, saleChannelId=self.otas.id, maxAvailability=0)

        self.assertEqual(
            self._rules(),
            [(self._day(0), self._day(0), self.booking.browse(), self.otas, -1, 0)],
        )

    def test_the_general_scope_is_left_untouched(self):
        general = self.env["pms.inventory.rule"].create(
            {
                "pms_property_id": self.property_channel.id,
                "room_type_id": self.room_type_channel.id,
                "date_from": self.night,
                "date_to": self.night,
                "quota": 3,
                "max_avail": 3,
            }
        )

        self._apply(maxAvailability=0)

        self.assertEqual((general.quota, general.max_avail), (3, 3))

    def test_a_change_for_an_agency_and_a_sale_channel_is_refused(self):
        with self.assertRaises(ValidationError):
            self._apply(saleChannelId=self.otas.id, maxAvailability=0)

    def test_a_change_without_values_is_refused(self):
        with self.assertRaises(ValidationError):
            self._apply()

    def test_a_value_below_no_limit_is_refused(self):
        with self.assertRaises(ValidationError):
            self._apply(quota=-2)

    def test_a_reversed_range_is_refused(self):
        with self.assertRaises(ValidationError):
            self._apply(dateFrom=self._day(3), dateTo=self._day(1), maxAvailability=0)

    def test_an_unknown_sale_channel_is_refused_before_writing(self):
        missing_id = (
            self.env["pms.sale.channel"].search([], order="id desc", limit=1).id + 1000
        )

        with self.assertRaises(MissingError):
            self._apply(agencyId=None, saleChannelId=missing_id, maxAvailability=0)

        self.assertEqual(self._rules(), [])

    # -- reading ---------------------------------------------------------------

    def test_reading_gives_the_nights_of_the_agency(self):
        self._apply(dateFrom=self._day(1), dateTo=self._day(2), maxAvailability=0)

        items = self._read()

        self.assertEqual(
            items,
            [
                (self._day(1), self.booking.id, None, -1, 0),
                (self._day(2), self.booking.id, None, -1, 0),
            ],
        )

    def test_reading_leaves_the_general_scope_out(self):
        self.env["pms.inventory.rule"].create(
            {
                "pms_property_id": self.property_channel.id,
                "room_type_id": self.room_type_channel.id,
                "date_from": self.night,
                "date_to": self.night,
                "max_avail": 0,
            }
        )

        items = self._read()

        self.assertEqual(items, [])

    def test_reading_filters_by_agency(self):
        self._apply(maxAvailability=0)
        self._apply(agencyId=None, saleChannelId=self.otas.id, maxAvailability=1)

        items = self._read(agencyIds=[self.booking.id])

        self.assertEqual(items, [(self._day(0), self.booking.id, None, -1, 0)])

    def test_an_agency_without_a_channel_takes_no_rule(self):
        with self.assertRaises(ValidationError):
            self._apply_unpatched(maxAvailability=0)

    def test_at_most_two_years_at_once(self):
        far = fields.Date.to_string(self.night + datetime.timedelta(days=800))
        with self.assertRaises(ValidationError):
            self._apply(dateTo=far, maxAvailability=0)

    def test_room_types_that_do_not_exist_are_refused(self):
        with self.assertRaises(ValidationError):
            self._apply(
                roomTypeIds=[self.room_type_channel.id, 999999], maxAvailability=0
            )

    # -- agencies that take inventory ------------------------------------------

    def test_reading_tells_the_rooms_the_agency_sells(self):
        for number in range(3):
            self.env["pms.room"].create(
                {
                    "pms_property_id": self.property_channel.id,
                    "name": f"Channel room {number}",
                    "room_type_id": self.room_type_channel.id,
                    "capacity": 2,
                }
            )
        self.room_type_channel.write({"default_quota": -1, "default_max_avail": -1})
        self._apply(dateTo=self._day(1), quota=2)
        self._apply(dateFrom=self._day(1), dateTo=self._day(1), maxAvailability=0)

        param = self.env.datamodels["pms.channel.inventory.search.param"](partial=True)
        param.pmsPropertyId = self.property_channel.id
        param.dateFrom = self._day(0)
        param.dateTo = self._day(1)
        rooms = {
            item.date: item.roomsOnSale
            for item in self._service().get_channel_inventory(param)
        }

        self.assertEqual(rooms, {self._day(0): 2, self._day(1): 0})

    def test_agencies_with_inventory_are_those_the_property_names(self):
        property_class = type(self.env["pms.property"])

        with patch.object(
            property_class,
            "_channel_inventory_agencies",
            lambda record: self.booking,
            create=True,
        ):
            agencies = self._service("agencies")._inventory_channel_agencies(
                self.property_channel.id
            )

        self.assertEqual(agencies, self.booking)

    def test_agencies_with_inventory_need_a_property(self):
        param = self.env.datamodels["pms.agency.search.param"](partial=True)
        param.inventoryChannels = True

        with self.assertRaises(ValidationError):
            self._service("agencies").get_agencies(param)

    # -- inventory kept per availability plan (temporary) ----------------------

    def _plan_inventory_nights(self):
        """Four nights with 3 free rooms each: the first three with a row of
        the plan (no quota and a maximum of 4, a quota of 1 left, a maximum
        of 0), the last one without. A general inventory rule closes the four
        nights (maximum 0), as the defaults of the room type often do in the
        properties kept per plan, which have no rules of their own."""
        if "pms.availability.plan.inventory" not in self.env:
            self.skipTest("The installed pms has no inventory per availability plan")
        # The inventory rules resolve the room types with rooms in the property.
        for number in range(3):
            self.env["pms.room"].create(
                {
                    "pms_property_id": self.property_channel.id,
                    "name": f"Plan room {number}",
                    "room_type_id": self.room_type_channel.id,
                    "capacity": 2,
                }
            )
        nights = [self.night + datetime.timedelta(days=offset) for offset in range(4)]
        self.env["pms.inventory.rule"].create(
            {
                "pms_property_id": self.property_channel.id,
                "room_type_id": self.room_type_channel.id,
                "date_from": nights[0],
                "date_to": nights[-1],
                "quota": -1,
                "max_avail": 0,
            }
        )
        self.env["pms.availability.plan.inventory"].create(
            [
                {
                    "availability_plan_id": self.availability_plan1.id,
                    "pms_property_id": self.property_channel.id,
                    "room_type_id": self.room_type_channel.id,
                    "date": night,
                    "quota": quota,
                    "max_avail": max_avail,
                }
                for night, quota, max_avail in (
                    (nights[0], -1, 4),
                    (nights[1], 1, -1),
                    (nights[2], -1, 0),
                )
            ]
        )
        rows = [
            {
                "room_type_id": self.room_type_channel.id,
                "date": night,
                "free_rooms": 3,
            }
            for night in nights
        ]
        return nights, rows

    def test_rooms_on_sale_follow_the_inventory_of_the_plan(self):
        """On the nights the plan has a row, the row decides, as for the sale;
        the night without one follows the inventory rules."""
        nights, rows = self._plan_inventory_nights()

        self._service("calendar")._apply_rooms_on_sale(
            rows,
            self.property_channel.id,
            nights[0],
            nights[-1],
            self.availability_plan1.id,
        )

        self.assertEqual([row["rooms_on_sale"] for row in rows], [3, 1, 0, 0])
        # The quota of the plan is already what is left: nothing has used it.
        self.assertEqual([row["quota_sold"] for row in rows[:3]], [0, 0, 0])

    def test_rooms_on_sale_without_plan_follow_the_inventory_rules(self):
        nights, rows = self._plan_inventory_nights()

        self._service("calendar")._apply_rooms_on_sale(
            rows, self.property_channel.id, nights[0], nights[-1]
        )

        self.assertEqual([row["rooms_on_sale"] for row in rows], [0, 0, 0, 0])
