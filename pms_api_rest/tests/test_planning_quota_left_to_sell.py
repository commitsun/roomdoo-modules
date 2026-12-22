# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""The planning shows and edits the quota LEFT to sell, as it always did.

A general ``pms.inventory.rule`` declares a cap that the resolver reduces by
what the scope has sold, cancelled nights included. The planning kept sending
and showing the quota as before, the quota left to sell, so a hotel writing 1
to put one more room on sale declared a cap of 1 that its own sales had
already spent, and the channels got 0. The planning now adds what is sold when
it saves and takes it off when it shows, with the count of the resolver.
"""
import datetime
import json
import unittest

from odoo import fields
from odoo.tests import tagged

from odoo.addons.base_rest.controllers.main import _PseudoCollection
from odoo.addons.component.core import WorkContext
from odoo.addons.pms.tests.common import TestPms


@tagged("post_install", "-at_install")
class TestPlanningQuotaLeftToSell(TestPms):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(user=cls.env["res.users"].browse(1))
        cls.env.user.pms_property_ids = [(4, cls.pms_property1.id)]
        cls.date = fields.Date.today() + datetime.timedelta(days=30)
        cls.quiet_date = cls.date + datetime.timedelta(days=1)
        # As in most room types of the properties on the new inventory: no
        # quota on sale unless a rule says otherwise.
        cls.room_type = cls.env["pms.room.type"].create(
            {
                "name": "Left to sell",
                "default_code": "LTS_RT",
                "class_id": cls.room_type_class1.id,
                "pms_property_ids": [(6, 0, cls.pms_property1.ids)],
                "default_quota": 0,
                "default_max_avail": -1,
            }
        )
        cls.rooms = cls.env["pms.room"].create(
            [
                {
                    "pms_property_id": cls.pms_property1.id,
                    "name": f"Left to sell {number}",
                    # Set explicitly: created in one batch, the autocompleted
                    # short name would be the same for all of them.
                    "short_name": f"LTS{number}",
                    "room_type_id": cls.room_type.id,
                    "capacity": 2,
                }
                for number in (1, 2, 3, 4)
            ]
        )
        sale_channel = cls.env["pms.sale.channel"].create(
            {"name": "Left to sell direct", "channel_type": "direct"}
        )
        reservations = cls.env["pms.reservation"].create(
            [
                {
                    "pms_property_id": cls.pms_property1.id,
                    "room_type_id": cls.room_type.id,
                    "preferred_room_id": room.id,
                    "checkin": cls.date,
                    "checkout": cls.date + datetime.timedelta(days=1),
                    "adults": 1,
                    "partner_name": "Guest",
                    "pricelist_id": cls.pricelist1.id,
                    "sale_channel_origin_id": sale_channel.id,
                }
                for room in cls.rooms[:2]
            ]
        )
        # A cancelled night spent its quota all the same.
        reservations[1].action_cancel()
        # The plan rules read only returns the nights with a restriction.
        cls.env["pms.availability.plan.rule"].create(
            [
                {
                    "availability_plan_id": cls.availability_plan1.id,
                    "pms_property_id": cls.pms_property1.id,
                    "room_type_id": cls.room_type.id,
                    "date_from": night,
                    "date_to": night,
                    "min_stay": 1,
                }
                for night in (cls.date, cls.quiet_date)
            ]
        )

    def _service(self, usage):
        collection = _PseudoCollection("pms.services", self.env)
        work = WorkContext(
            model_name="rest.service.registration", collection=collection
        )
        return work.component(usage=usage)

    def _save(self, quota, date=None):
        """Save the quota of a night as the planning does."""
        payload = self.env.datamodels["pms.availability.plan.rule.info"](partial=True)
        payload.pmsPropertyId = self.pms_property1.id
        payload.roomTypeId = self.room_type.id
        payload.availabilityPlanId = self.availability_plan1.id
        payload.date = fields.Date.to_string(date or self.date)
        payload.quota = quota
        self._service("availability-plans")._bridge_inventory([payload])
        self.env.flush_all()

    def _declared(self, date=None):
        date = date or self.date
        return self.env["pms.inventory.rule"].get_inventory(
            self.pms_property1.id, date, date, room_type_ids=self.room_type.ids
        )[(self.room_type.id, date)]["quota"]

    def _cap(self):
        return self.env["pms.inventory.rule"].get_inventory_caps(
            self.pms_property1.id,
            self.date,
            self.date,
            room_type_ids=self.room_type.ids,
        )[(self.room_type.id, self.date)]

    def _calendar_quota(self, date=None, plan=None):
        date = date or self.date
        search_param = self.env.datamodels["pms.calendar.search.param"](
            dateFrom=str(self.date),
            dateTo=str(self.quiet_date),
            pmsPropertyId=self.pms_property1.id,
            availabilityPlanId=(plan or self.availability_plan1).id,
            pricelistId=self.pricelist1.id,
        )
        self.env.flush_all()
        rows = self._service("calendar").get_prices_rules_calendar(search_param)
        rows = json.loads(json.dumps([row.dump() for row in rows]))
        night = [
            item
            for row in rows
            if row["roomTypeId"] == self.room_type.id
            for item in row["dates"]
            if item["date"][:10] == str(date)
        ]
        self.assertEqual(len(night), 1)
        return night[0]["quota"]

    def _plan_rules_quota(self):
        search_param = self.env.datamodels["pms.availability.plan.rule.search.param"](
            dateFrom=str(self.date),
            dateTo=str(self.date),
            pmsPropertyId=self.pms_property1.id,
        )
        self.env.flush_all()
        rules = self._service("availability-plans").get_availability_plan_rules(
            self.availability_plan1.id, search_param
        )
        night = [rule for rule in rules if rule.roomTypeId == self.room_type.id]
        self.assertEqual(len(night), 1)
        return night[0].quota

    def test_the_night_has_two_nights_sold(self):
        """Guard for the scenario: one reservation and one cancelled."""
        consumption = self.env["pms.inventory.rule"]._get_quota_consumption(
            self.pms_property1.id,
            self.date,
            self.date,
            room_type_ids=self.room_type.ids,
        )
        self.assertEqual(consumption.get(("general", self.room_type.id, self.date)), 2)

    def test_saving_one_puts_one_more_room_on_sale(self):
        """The regression: the cap declared was 1, already spent by the two
        nights sold, and the channels got 0 with two rooms free."""
        self._save(1)
        self.assertEqual(self._declared(), 3)
        self.assertEqual(self._cap(), 1)

    def test_the_calendar_shows_the_quota_left(self):
        self._save(1)
        self.assertEqual(self._calendar_quota(), 1)

    def test_the_plan_rules_show_the_quota_left(self):
        self._save(1)
        self.assertEqual(self._plan_rules_quota(), 1)

    def test_saving_what_is_shown_keeps_the_cap(self):
        """A cell saved for another field sends back the quota it shows:
        the declared cap must not drift."""
        self._save(1)
        self._save(self._calendar_quota())
        self.assertEqual(self._declared(), 3)

    def test_zero_closes_the_night(self):
        self._save(0)
        self.assertEqual(self._cap(), 0)
        self.assertEqual(self._calendar_quota(), 0)

    def test_no_limit_stays_no_limit(self):
        self._save(-1)
        self.assertEqual(self._declared(), -1)
        self.assertIsNone(self._cap())
        self.assertEqual(self._calendar_quota(), -1)

    def test_a_cap_already_spent_shows_zero(self):
        """A cap declared below what is sold, as the planning wrote it
        before this fix: nothing left, never a negative quota."""
        self.env["pms.inventory.rule"].create(
            {
                "pms_property_id": self.pms_property1.id,
                "room_type_id": self.room_type.id,
                "date_from": self.date,
                "date_to": self.date,
                "quota": 1,
                "max_avail": -1,
            }
        )
        self.assertEqual(self._calendar_quota(), 0)

    def test_a_night_without_sales_is_saved_as_sent(self):
        self._save(3, date=self.quiet_date)
        self.assertEqual(self._declared(self.quiet_date), 3)
        self.assertEqual(self._calendar_quota(self.quiet_date), 3)

    def test_the_row_of_a_plan_keeps_its_reading(self):
        """A property that works per plan reads the quota of the plan as it
        is stored: it is not translated."""
        if "pms.availability.plan.inventory" not in self.env:
            raise unittest.SkipTest("The pms module keeps no inventory per plan.")
        self.env["pms.availability.plan.inventory"].create(
            {
                "availability_plan_id": self.availability_plan1.id,
                "pms_property_id": self.pms_property1.id,
                "room_type_id": self.room_type.id,
                "date": self.date,
                "quota": 2,
                "max_avail": 3,
            }
        )
        self.assertEqual(self._calendar_quota(), 2)
