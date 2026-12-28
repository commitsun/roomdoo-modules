# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""``POST /pricelists/<id>/pricelist-items/remove`` takes away the price of a
day so the rule prices it again: the cascade from the base room type, or the
formula of the pricelist. A room type priced only by hand keeps its price."""

import datetime

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from odoo.addons.base_rest.controllers.main import _PseudoCollection
from odoo.addons.component.core import WorkContext
from odoo.addons.pms.tests.common import TestPms


@tagged("post_install", "-at_install")
class TestPricelistItemRemove(TestPms):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(
            context=dict(cls.env.context, connector_no_export=True),
            user=cls.env["res.users"].browse(1),
        )
        cls.night = fields.Date.today() + datetime.timedelta(days=20)
        cls.pricelist = cls.env["product.pricelist"].create(
            {
                "name": "Directa",
                "availability_plan_id": cls.availability_plan1.id,
                "is_pms_available": True,
            }
        )
        cls.property = cls.env["pms.property"].create(
            {
                "name": "Remove property",
                "company_id": cls.company1.id,
                "default_pricelist_id": cls.pricelist.id,
            }
        )
        cls.env.user.pms_property_ids = [(4, cls.property.id)]

        def room_type(code, base=None):
            return cls.env["pms.room.type"].create(
                {
                    "pms_property_ids": [(4, cls.property.id)],
                    "name": code,
                    "default_code": code,
                    "class_id": cls.room_type_class1.id,
                    "price_base_room_type_id": base.id if base else False,
                    "price_derivation_type": "amount",
                    "price_derivation_value": 20,
                }
            )

        cls.standard = room_type("STDR")
        cls.suite = room_type("SUIR", cls.standard)

    def _service(self):
        collection = _PseudoCollection("pms.services", self.env)
        work = WorkContext(
            model_name="rest.service.registration", collection=collection
        )
        return work.component(usage="pricelists")

    def _price(self, room_type, price, pricelist=None, day=None):
        day = day or self.night
        return self.env["product.pricelist.item"].create(
            {
                "pricelist_id": (pricelist or self.pricelist).id,
                "applied_on": "0_product_variant",
                "product_id": room_type.product_id.id,
                "pms_property_ids": [(4, self.property.id)],
                "date_start_consumption": day,
                "date_end_consumption": day,
                "compute_price": "fixed",
                "fixed_price": price,
            }
        )

    def _remove(self, room_type, pricelist=None, day=None):
        pricelist = pricelist or self.pricelist
        item = self.env.datamodels["pms.pricelist.item.info"](partial=True)
        item.roomTypeId = room_type.id
        item.pricelistId = pricelist.id
        item.pmsPropertyId = self.property.id
        item.date = fields.Date.to_string(day or self.night)
        info = self.env.datamodels["pms.pricelist.items.info"](partial=True)
        info.pricelistItems = [item]
        self._service().remove_pricelist_items(pricelist.id, info)

    def test_a_derived_room_type_goes_back_to_the_cascade(self):
        self._price(self.standard, 100)
        own = self._price(self.suite, 150)

        self._remove(self.suite)

        self.assertFalse(own.exists())
        self.assertTrue(
            self.suite._get_price_derivation(self.pricelist),
            "the suite is priced again from the standard (100 + 20)",
        )

    def test_only_that_day_goes(self):
        self._price(self.suite, 150)
        next_day = self.night + datetime.timedelta(days=1)
        kept = self._price(self.suite, 160, day=next_day)

        self._remove(self.suite)

        self.assertTrue(kept.exists())

    def test_a_room_type_priced_only_by_hand_keeps_its_price(self):
        own = self._price(self.standard, 100)

        with self.assertRaises(ValidationError):
            self._remove(self.standard)
        self.assertTrue(own.exists())

    def test_a_computed_pricelist_goes_back_to_its_formula(self):
        booking = self.env["product.pricelist"].create({"name": "Booking"})
        self.env["product.pricelist.item"].create(
            {
                "pricelist_id": booking.id,
                "applied_on": "3_global",
                "compute_price": "formula",
                "base": "pricelist",
                "base_pricelist_id": self.pricelist.id,
                "price_discount": -26,
            }
        )
        # The standard has no base: in Booking the formula takes over.
        own = self._price(self.standard, 130, pricelist=booking)

        self._remove(self.standard, pricelist=booking)

        self.assertFalse(own.exists())

    def test_a_rule_for_a_period_is_never_removed(self):
        period = self._price(self.suite, 150)
        period.date_end_consumption = self.night + datetime.timedelta(days=5)

        self._remove(self.suite)

        self.assertTrue(period.exists())

    def test_items_of_another_pricelist_are_refused(self):
        other = self.env["product.pricelist"].create({"name": "Other"})
        item = self.env.datamodels["pms.pricelist.item.info"](partial=True)
        item.roomTypeId = self.suite.id
        item.pricelistId = other.id
        item.pmsPropertyId = self.property.id
        item.date = fields.Date.to_string(self.night)
        info = self.env.datamodels["pms.pricelist.items.info"](partial=True)
        info.pricelistItems = [item]

        with self.assertRaises(ValidationError):
            self._service().remove_pricelist_items(self.pricelist.id, info)

    def test_a_night_already_gone_keeps_its_price(self):
        yesterday = fields.Date.today() - datetime.timedelta(days=1)
        gone = self._price(self.suite, 150, day=yesterday)

        self._remove(self.suite, day=yesterday)

        self.assertTrue(gone.exists())
