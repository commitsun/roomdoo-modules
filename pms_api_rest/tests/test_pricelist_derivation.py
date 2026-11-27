# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""``GET /pricelists`` tells the rule of a pricelist computed from another one,
so the price planning can show how its prices are made (read only).

Only the simple case is told: one formula on another pricelist, for every
product and date. Anything else stays without a rule, as before.
"""

from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.base_rest.controllers.main import _PseudoCollection
from odoo.addons.component.core import WorkContext
from odoo.addons.pms.tests.common import TestPms


@tagged("post_install", "-at_install")
class TestPricelistDerivation(TestPms, AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(user=cls.env["res.users"].browse(1))
        cls.base = cls.env["product.pricelist"].create({"name": "Base"})
        cls.derived = cls.env["product.pricelist"].create({"name": "OTA"})

    def _service(self):
        collection = _PseudoCollection("pms.services", self.env)
        work = WorkContext(
            model_name="rest.service.registration", collection=collection
        )
        return work.component(usage="pricelists")

    def _rule(self, pricelist, **values):
        return self.env["product.pricelist.item"].create(
            {
                "pricelist_id": pricelist.id,
                "applied_on": "3_global",
                "compute_price": "formula",
                "base": "pricelist",
                "base_pricelist_id": self.base.id,
                **values,
            }
        )

    def test_rule_of_a_derived_pricelist(self):
        self._rule(
            self.derived, price_discount=-26, price_round=1, price_surcharge=-0.01
        )

        derivation = self._service()._get_pricelist_derivation(self.derived)

        self.assertEqual(derivation.basePricelistId, self.base.id)
        self.assertEqual(derivation.percent, 26)
        self.assertEqual(derivation.rounding, 1)
        self.assertEqual(derivation.amount, -0.01)
        self.assertIsNone(derivation.minMargin)

    def test_no_rule_for_a_pricelist_priced_by_hand(self):
        self.assertIsNone(self._service()._get_pricelist_derivation(self.base))

    def test_no_rule_when_there_are_several(self):
        self._rule(self.derived, price_discount=-10)
        self._rule(self.derived, price_discount=-20)

        self.assertIsNone(self._service()._get_pricelist_derivation(self.derived))

    def test_rule_on_the_rooms_category_counts(self):
        rooms = self.env["product.category"].create({"name": "Rooms"})
        self._rule(
            self.derived,
            applied_on="2_product_category",
            categ_id=rooms.id,
            price_discount=-15,
        )

        derivation = self._service()._get_pricelist_derivation(self.derived)

        self.assertEqual(derivation.percent, 15)

    def test_rule_of_another_property_is_not_this_ones(self):
        self._rule(
            self.derived,
            price_discount=-26,
            pms_property_ids=[(4, self.pms_property1.id)],
        )
        other = self.env["pms.property"].create(
            {
                "name": "Other property",
                "company_id": self.company1.id,
                "default_pricelist_id": self.base.id,
            }
        )

        service = self._service()
        self.assertIsNotNone(
            service._get_pricelist_derivation(self.derived, self.pms_property1.id)
        )
        self.assertIsNone(service._get_pricelist_derivation(self.derived, other.id))
