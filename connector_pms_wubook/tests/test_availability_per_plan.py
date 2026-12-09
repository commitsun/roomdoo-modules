# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""What Wubook is told a property that still works per plan has for sale.

TEMPORARY, as ``pms.availability.plan.inventory``. Such a property has no
general inventory rules, so the general scope only has the room type
defaults, ``0`` for most room types, and every night exported went out
closed. Wubook gets the inventory of the plan of the backend's parity
pricelist instead, as it did before the inventory moved to
``pms.inventory.rule``.
"""
from datetime import timedelta
from unittest import SkipTest

from odoo.tests.common import tagged

from .test_availability_plan_ranges import RangeCase

PLAN_INVENTORY_MODEL = "pms.availability.plan.inventory"
NO_EXPORT = {"connector_no_export": True}


@tagged("post_install", "-at_install")
class TestPropertyAvailabilityPerPlan(RangeCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if PLAN_INVENTORY_MODEL not in cls.env:
            raise SkipTest("This pms has no inventory per availability plan.")
        cls.rooms = cls.env["pms.room"].create(
            [
                {
                    "name": f"Per plan 10{index}",
                    "short_name": f"PP0{index}",
                    "pms_property_id": cls.pms_property.id,
                    "room_type_id": cls.room_type_a.id,
                    "capacity": 2,
                }
                for index in range(3)
            ]
        )
        cls.property_binding = cls.env[
            "channel.wubook.pms.property.availability"
        ].create(
            {
                "odoo_id": cls.pms_property.id,
                "backend_id": cls.backend.id,
                "external_id": cls.pms_property.id,
            }
        )
        # As in most room types of these properties: the defaults close the
        # sale and the rules of each plan opened it.
        cls.room_type_a.with_context(**NO_EXPORT).default_quota = 0
        cls.parity_plan = cls.env["pms.availability.plan"].create(
            {"name": "Parity plan"}
        )
        cls.other_plan = cls.env["pms.availability.plan"].create({"name": "Other plan"})
        parity_pricelist = cls.env["product.pricelist"].create(
            {
                "name": "Parity pricelist",
                "company_id": cls.company.id,
                "availability_plan_id": cls.parity_plan.id,
            }
        )
        cls.env["channel.wubook.product.pricelist"].with_context(**NO_EXPORT).create(
            {
                "odoo_id": parity_pricelist.id,
                "backend_id": cls.backend.id,
                "external_id": cls.backend.pricelist_external_id,
            }
        )
        cls.night = cls.today + timedelta(days=10)

    def _make_row(self, plan, night, quota=-1, max_avail=-1):
        return (
            self.env[PLAN_INVENTORY_MODEL]
            .with_context(**NO_EXPORT)
            .create(
                {
                    "availability_plan_id": plan.id,
                    "pms_property_id": self.pms_property.id,
                    "room_type_id": self.room_type_a.id,
                    "date": night,
                    "quota": quota,
                    "max_avail": max_avail,
                }
            )
        )

    def _avail(self, night):
        """:return: what the export of ``night`` publishes for each room
        type."""
        self.property_binding.with_context(**NO_EXPORT)._wubook_stage_pending_window(
            night, night
        )
        with self.backend.work_on("channel.wubook.pms.property.availability") as work:
            mapper = work.component(usage="export.mapper")
        values = mapper.map_record(self.property_binding).values()
        return [
            item["avail"]
            for item in values.get("availabilities") or []
            if item["date"] == night
        ]

    def test_the_row_of_the_parity_plan_is_what_is_published(self):
        """The regression: with no general rule and the room type defaults
        at ``0``, the night went out closed with rooms to sell."""
        self._make_row(self.parity_plan, self.night, quota=2)
        self.assertEqual(self._avail(self.night), [2])

    def test_the_lowest_limit_of_the_row_applies(self):
        self._make_row(self.parity_plan, self.night, quota=2, max_avail=1)
        self.assertEqual(self._avail(self.night), [1])

    def test_a_row_with_no_limit_sells_every_free_room(self):
        """As a rule with no limit did: not capped by the default the
        connector holds for the room type."""
        self._make_row(self.parity_plan, self.night)
        self.assertEqual(self._avail(self.night), [3])

    def test_the_free_rooms_cap_the_row(self):
        self._make_row(self.parity_plan, self.night, quota=5)
        self.assertEqual(self._avail(self.night), [3])

    def test_a_row_at_zero_closes_the_night(self):
        self._make_row(self.parity_plan, self.night, quota=0)
        self.assertEqual(self._avail(self.night), [0])

    def test_the_other_plans_never_reach_wubook(self):
        self._make_row(self.parity_plan, self.night, quota=2)
        self._make_row(self.other_plan, self.night, quota=0)
        self.assertEqual(self._avail(self.night), [2])

    def test_a_night_without_a_row_is_resolved_as_before(self):
        """Nothing opens a night the parity plan has no row for: the general
        scope decides, as for any other property."""
        self._make_row(self.parity_plan, self.night, quota=2)
        self._make_row(self.other_plan, self.night + timedelta(days=1), quota=2)
        self.assertEqual(self._avail(self.night + timedelta(days=1)), [0])

    def test_without_a_parity_pricelist_the_general_scope_decides(self):
        self._make_row(self.parity_plan, self.night, quota=2)
        self.backend.with_context(**NO_EXPORT).pricelist_external_id = 999
        self.assertEqual(self._avail(self.night), [0])
