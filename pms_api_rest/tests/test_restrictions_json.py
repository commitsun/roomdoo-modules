# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""The restrictions an API client receives.

The sale restrictions are date ranges a plan can inherit, so what a client
receives are the runs of equal nights its main plan resolves; a night no rule
covers is not sent, and the last run is sent too.
"""

from datetime import timedelta

from odoo import fields
from odoo.tests import tagged

from odoo.addons.pms.tests.common import TestPms


@tagged("post_install", "-at_install")
class TestRestrictionsJson(TestPms):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.room_type_class1.pms_property_ids = [(6, 0, cls.pms_property1.ids)]
        cls.room_type = cls.env["pms.room.type"].create(
            {
                "pms_property_ids": [(6, 0, cls.pms_property1.ids)],
                "name": "Double Restrictions Test",
                "default_code": "DBL_RST",
                "class_id": cls.room_type_class1.id,
                "list_price": 50,
            }
        )
        cls.client = cls.env["res.users"].create(
            {
                "name": "API Client Restrictions",
                "login": "api_client_restrictions",
                "company_id": cls.company1.id,
                "company_ids": [(6, 0, cls.company1.ids)],
                "pms_property_id": cls.pms_property1.id,
                "pms_property_ids": [(6, 0, cls.pms_property1.ids)],
                "pms_api_client": True,
            }
        )
        cls.env["ota.property.settings"].create(
            {
                "pms_property_id": cls.pms_property1.id,
                "agency_id": cls.client.partner_id.id,
                "main_avail_plan_id": cls.availability_plan1.id,
                "main_pricelist_id": cls.pricelist1.id,
            }
        )
        cls.today = fields.Date.today()

    def _rule(self, first, last, plan=None, **values):
        return self.env["pms.availability.plan.rule"].create(
            {
                "availability_plan_id": (plan or self.availability_plan1).id,
                "pms_property_id": self.pms_property1.id,
                "room_type_id": self.room_type.id,
                "date_from": self.today + timedelta(days=first),
                "date_to": self.today + timedelta(days=last),
                **values,
            }
        )

    def _restrictions(self, last):
        return self.pms_property1.generate_restrictions_json(
            date_from=self.today,
            date_to=self.today + timedelta(days=last),
            pms_property_id=self.pms_property1.id,
            room_type_id=self.room_type.id,
            client=self.client,
        )

    def test_runs_of_equal_nights_and_the_last_one(self):
        self._rule(0, 2, min_stay=2)
        self._rule(3, 4, min_stay=3)
        self._rule(6, 6, min_stay=2)

        def night(days):
            return str(self.today + timedelta(days=days))

        self.assertEqual(
            [
                (rule["date_from"], rule["date_to"], rule["min_stay"])
                for rule in self._restrictions(6)
            ],
            [
                (night(0), night(2), 2),
                (night(3), night(4), 3),
                (night(6), night(6), 2),
            ],
        )

    def test_only_the_main_plan_of_the_client(self):
        other_plan = self.env["pms.availability.plan"].create(
            {"name": "Other plan", "pms_property_ids": [(6, 0, self.pms_property1.ids)]}
        )
        self._rule(0, 0, plan=other_plan, min_stay=4)
        self.assertFalse(self._restrictions(0))
