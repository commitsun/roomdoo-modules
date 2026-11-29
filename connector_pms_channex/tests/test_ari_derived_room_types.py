# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""A room type priced from another one (Suite = Double + 20) follows it on
Channex: a new price of the base, or a new variation, reaches the rate plans
of both. Before, only the room type whose item changed was published again."""

import unittest

from odoo.tests import tagged

from .test_ari_restrictions import ChannexRestrictionsCase


@tagged("post_install", "-at_install")
class TestChannexDerivedRoomTypes(ChannexRestrictionsCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if "price_base_room_type_id" not in cls.env["pms.room.type"]._fields:
            raise unittest.SkipTest("The pms module does not derive room type prices.")
        cls.suite = cls._make_room_type("Suite CHX", "SUCX")
        cls.env["pms.room"].create(
            {
                "name": "CHX-201",
                "pms_property_id": cls.pms_property.id,
                "room_type_id": cls.suite.id,
                "capacity": 2,
            }
        )
        cls.suite.with_context(connector_no_export=True).write(
            {
                "price_base_room_type_id": cls.room_type.id,
                "price_derivation_type": "amount",
                "price_derivation_value": 20,
            }
        )

    def setUp(self):
        super().setUp()
        self._bind_and_export("channel.channex.pms.room.type", self.suite)
        # The pricelist is connected already: its rate plans for the suite
        # come from syncing them.
        self._settle(self.backend.channex_sync_rate_plans)
        self._publish()
        self.server.calls.clear()
        self.suite_plan = self._rate_plans().filtered(
            lambda plan: plan.room_type_binding_id.odoo_id == self.suite
            and plan.board_service_id == self.room_only
        )

    def _suite_price(self, night):
        return self._rates(self.suite_plan, night)[2]

    def test_the_suite_is_published_from_the_double(self):
        self.assertEqual(self._suite_price(self.night), "120.00")

    def test_a_new_price_of_the_base_reaches_the_derived_room_type(self):
        self._item(
            self.room_type.product_id,
            150,
            date_start_consumption=self.night,
            date_end_consumption=self.night,
        )
        self._publish()

        self.assertEqual(self._suite_price(self.night), "170.00")
        self.assertEqual(self._suite_price(self._days(1)), "120.00")

    def test_a_new_variation_reaches_the_derived_room_type(self):
        self.suite.price_derivation_value = 30
        self._publish()

        self.assertEqual(self._suite_price(self.night), "130.00")

    def test_unlinking_the_base_prices_the_suite_by_its_own_rule(self):
        self._item(self.suite.product_id, 90)
        self._publish()
        self.assertEqual(self._suite_price(self.night), "90.00")

        self.suite.price_base_room_type_id = False
        self._publish()

        self.assertEqual(self._suite_price(self.night), "90.00")
