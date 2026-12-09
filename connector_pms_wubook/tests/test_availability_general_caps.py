# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""What Wubook is told when a general rule declares no limit.

The inventory resolver returns ``None`` for a night with no limit, both when a
general rule sets no limit and when no rule covers the night and the room type
defaults set none. The export read every ``None`` as "nothing declared" and
capped the night with the default availability stored on the room type
binding, so a rule with no limit went out closed whenever that default was
``0``. Only the night with no rule takes that default.
"""
from datetime import timedelta

from odoo.tests.common import tagged

from .test_availability_plan_ranges import RangeCase

NO_EXPORT = {"connector_no_export": True}


@tagged("post_install", "-at_install")
class TestPropertyAvailabilityGeneralCaps(RangeCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.rooms = cls.env["pms.room"].create(
            [
                {
                    "name": f"General cap 20{index}",
                    "short_name": f"GC0{index}",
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
        # The binding default that used to cap the night: 0, as in the room
        # types where every night with a rule with no limit went out closed.
        cls.room_type_a_binding.with_context(**NO_EXPORT).default_quota = 0
        cls.night = cls.today + timedelta(days=10)

    def _make_inventory_rule(self, quota=-1, max_avail=-1, night=None):
        night = night or self.night
        return (
            self.env["pms.inventory.rule"]
            .with_context(**NO_EXPORT)
            .create(
                {
                    "pms_property_id": self.pms_property.id,
                    "room_type_id": self.room_type_a.id,
                    "date_from": night,
                    "date_to": night,
                    "quota": quota,
                    "max_avail": max_avail,
                }
            )
        )

    def _set_room_type_defaults(self, quota, max_avail):
        self.room_type_a.with_context(**NO_EXPORT).write(
            {"default_quota": quota, "default_max_avail": max_avail}
        )

    def _avail(self, night=None):
        """:return: what the export of ``night`` publishes for each room
        type."""
        night = night or self.night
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

    def test_the_binding_default_is_zero(self):
        """Guard for the scenario: the regression only shows with it."""
        self.assertEqual(self.room_type_a_binding.default_availability, 0)

    def test_a_rule_with_no_limit_sells_every_free_room(self):
        """The regression: the night went out at 0 with three rooms free."""
        self._set_room_type_defaults(0, -1)
        self._make_inventory_rule()
        self.assertEqual(self._avail(), [3])

    def test_only_the_night_without_rule_takes_the_binding_default(self):
        """Same room type and defaults with no limit: the night a rule with
        no limit wins sells every free room, the next one, with no rule, is
        capped by the binding default as before."""
        self._set_room_type_defaults(-1, -1)
        self._make_inventory_rule()
        self.assertEqual(self._avail(), [3])
        self.assertEqual(self._avail(self.night + timedelta(days=1)), [0])

    def test_the_quota_of_the_rule_still_caps(self):
        self._make_inventory_rule(quota=2)
        self.assertEqual(self._avail(), [2])

    def test_the_max_avail_of_the_rule_still_caps(self):
        self._make_inventory_rule(max_avail=1)
        self.assertEqual(self._avail(), [1])

    def test_a_rule_at_zero_still_closes_the_night(self):
        self._make_inventory_rule(quota=0)
        self.assertEqual(self._avail(), [0])

    def test_a_night_without_rule_takes_the_room_type_defaults(self):
        """Unchanged on purpose: with no rule the room type defaults decide,
        and a default quota of 0 keeps the night closed."""
        self._set_room_type_defaults(0, -1)
        self.assertEqual(self._avail(), [0])


@tagged("post_install", "-at_install")
class TestPropertyAvailabilityGeneralCapsSharedRoomType(RangeCase):
    """Two properties of one company share a room type, each one with its own
    Wubook backend: the rules of one property neither open nor cap the nights
    the other one publishes."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.property_b = cls.env["pms.property"].create(
            {
                "name": "Shared type property B",
                "company_id": cls.company.id,
                "default_pricelist_id": cls.pricelist_default.id,
            }
        )
        cls.room_type_a.with_context(**NO_EXPORT).pms_property_ids = [
            (6, 0, [cls.pms_property.id, cls.property_b.id])
        ]
        cls.env["pms.room"].create(
            [
                {
                    "name": f"Shared A 30{index}",
                    "short_name": f"SA0{index}",
                    "pms_property_id": cls.pms_property.id,
                    "room_type_id": cls.room_type_a.id,
                    "capacity": 2,
                }
                for index in range(3)
            ]
            + [
                {
                    "name": f"Shared B 40{index}",
                    "short_name": f"SB0{index}",
                    "pms_property_id": cls.property_b.id,
                    "room_type_id": cls.room_type_a.id,
                    "capacity": 2,
                }
                for index in range(2)
            ]
        )
        cls.backend_b = cls.env["channel.wubook.backend"].create(
            {
                "name": "Shared type backend B",
                "pms_property_id": cls.property_b.id,
                "backend_type_id": cls.backend.backend_type_id.id,
                "username": "X",
                "password": "X",
                "property_code": "Y",
                "pkey": "X",
                "pricelist_external_id": 1,
                "wubook_payment_method_line_id": (
                    cls.backend.wubook_payment_method_line_id.id
                ),
            }
        )
        cls.room_type_b_binding = cls.env["channel.wubook.pms.room.type"].create(
            {
                "odoo_id": cls.room_type_a.id,
                "backend_id": cls.backend_b.id,
                "external_id": 222,
            }
        )
        cls.binding_a, cls.binding_b = cls.env[
            "channel.wubook.pms.property.availability"
        ].create(
            [
                {
                    "odoo_id": cls.pms_property.id,
                    "backend_id": cls.backend.id,
                    "external_id": cls.pms_property.id,
                },
                {
                    "odoo_id": cls.property_b.id,
                    "backend_id": cls.backend_b.id,
                    "external_id": cls.property_b.id,
                },
            ]
        )
        # The binding defaults that capped the nights of a rule with no limit.
        for binding in cls.room_type_a_binding | cls.room_type_b_binding:
            binding.with_context(**NO_EXPORT).default_quota = 0
        cls.room_type_a.with_context(**NO_EXPORT).write(
            {"default_quota": -1, "default_max_avail": -1}
        )
        cls.night = cls.today + timedelta(days=10)

    def _make_inventory_rule(self, pms_property, quota=-1, max_avail=-1):
        return (
            self.env["pms.inventory.rule"]
            .with_context(**NO_EXPORT)
            .create(
                {
                    "pms_property_id": pms_property.id,
                    "room_type_id": self.room_type_a.id,
                    "date_from": self.night,
                    "date_to": self.night,
                    "quota": quota,
                    "max_avail": max_avail,
                }
            )
        )

    def _avail(self, property_binding):
        """:return: what the export of the night publishes for the property
        of ``property_binding``."""
        property_binding.with_context(**NO_EXPORT)._wubook_stage_pending_window(
            self.night, self.night
        )
        backend = property_binding.backend_id
        with backend.work_on("channel.wubook.pms.property.availability") as work:
            mapper = work.component(usage="export.mapper")
        values = mapper.map_record(property_binding).values()
        return [
            item["avail"]
            for item in values.get("availabilities") or []
            if item["date"] == self.night
        ]

    def test_the_binding_defaults_are_zero(self):
        """Guard for the scenario: the regression only shows with them."""
        self.assertEqual(self.room_type_a_binding.default_availability, 0)
        self.assertEqual(self.room_type_b_binding.default_availability, 0)

    def test_each_property_sells_its_own_free_rooms(self):
        self._make_inventory_rule(self.pms_property)
        self._make_inventory_rule(self.property_b)
        self.assertEqual(self._avail(self.binding_a), [3])
        self.assertEqual(self._avail(self.binding_b), [2])

    def test_a_rule_of_another_property_does_not_open_the_night(self):
        """The rule with no limit of property B does not count as declared
        for property A: its night has no rule and keeps the binding
        default."""
        self._make_inventory_rule(self.property_b)
        self.assertEqual(self._avail(self.binding_a), [0])
        self.assertEqual(self._avail(self.binding_b), [2])

    def test_a_rule_of_another_property_does_not_cap_the_night(self):
        self._make_inventory_rule(self.pms_property)
        self._make_inventory_rule(self.property_b, quota=1)
        self.assertEqual(self._avail(self.binding_a), [3])
        self.assertEqual(self._avail(self.binding_b), [1])
