# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""The price grid of the planning shows the inventory of the plan asked for.

A property whose revenue team works per plan keeps the quota and the maximum
availability of every plan in ``pms.availability.plan.inventory`` (temporary).
The planning reads them in ``GET /calendar/calendar-prices-rules``: it has to
show those of the plan it asks for, as the plan rules did, and the general
inventory rules where the property has no rows per plan.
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
class TestCalendarInventoryPerPlan(TestPms):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if "pms.availability.plan.inventory" not in cls.env:
            raise unittest.SkipTest("The pms module keeps no inventory per plan.")
        cls.env = cls.env(user=cls.env["res.users"].browse(1))
        cls.env.user.pms_property_ids = [(4, cls.pms_property1.id)]
        cls.date = fields.Date.today() + datetime.timedelta(days=30)
        cls.other_date = cls.date + datetime.timedelta(days=1)
        cls.room_type = cls.env["pms.room.type"].create(
            {
                "name": "Per plan",
                "default_code": "PPL_RT",
                "class_id": cls.room_type_class1.id,
                "pms_property_ids": [(6, 0, cls.pms_property1.ids)],
            }
        )
        for number in (1, 2, 3):
            cls.env["pms.room"].create(
                {
                    "pms_property_id": cls.pms_property1.id,
                    "name": f"Per plan {number}",
                    "room_type_id": cls.room_type.id,
                    "capacity": 2,
                }
            )
        cls.plan_a = cls.availability_plan1
        cls.plan_b = cls.env["pms.availability.plan"].create({"name": "Per plan B"})
        Inventory = cls.env["pms.availability.plan.inventory"]
        for plan, quota, max_avail in ((cls.plan_a, 2, 3), (cls.plan_b, 0, 1)):
            Inventory.create(
                {
                    "availability_plan_id": plan.id,
                    "pms_property_id": cls.pms_property1.id,
                    "room_type_id": cls.room_type.id,
                    "date": cls.date,
                    "quota": quota,
                    "max_avail": max_avail,
                }
            )
        # A general rule over both nights: the night without rows per plan
        # keeps reading it.
        cls.env["pms.inventory.rule"].create(
            {
                "pms_property_id": cls.pms_property1.id,
                "room_type_id": cls.room_type.id,
                "date_from": cls.date,
                "date_to": cls.other_date,
                "quota": 5,
                "max_avail": 6,
            }
        )

    def _service(self, usage):
        collection = _PseudoCollection("pms.services", self.env)
        work = WorkContext(
            model_name="rest.service.registration", collection=collection
        )
        return work.component(usage=usage)

    def _night(self, plan, date):
        search_param = self.env.datamodels["pms.calendar.search.param"](
            dateFrom=str(self.date),
            dateTo=str(self.other_date),
            pmsPropertyId=self.pms_property1.id,
            availabilityPlanId=plan.id,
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
        return night[0]

    def test_the_quota_of_the_plan_asked_for(self):
        night = self._night(self.plan_a, self.date)
        self.assertEqual((night["quota"], night["maxAvail"]), (2, 3))

    def test_another_plan_shows_its_own_quota(self):
        night = self._night(self.plan_b, self.date)
        self.assertEqual((night["quota"], night["maxAvail"]), (0, 1))

    def test_a_night_without_rows_per_plan_reads_the_general_rule(self):
        night = self._night(self.plan_a, self.other_date)
        self.assertEqual((night["quota"], night["maxAvail"]), (5, 6))
