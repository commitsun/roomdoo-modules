# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""A company can keep the pricelists shared by other companies out of its hotels.

A pricelist without properties and without company is offered to every hotel
of the instance. A company that works only with its own pricelists marks
``pms_own_pricelists_only`` and its hotels stop listing those shared ones,
while the ones assigned to the hotel or to the company keep showing.
"""
from odoo.tests import tagged

from odoo.addons.base_rest.controllers.main import _PseudoCollection
from odoo.addons.component.core import WorkContext
from odoo.addons.pms.tests.common import TestPms


@tagged("post_install", "-at_install")
class TestCompanyOwnPricelists(TestPms):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # The endpoint sudo()es its own lookups; use admin so record rules do
        # not interfere with the access checks.
        cls.env = cls.env(user=cls.env["res.users"].browse(1))
        cls.pms_property1.user_ids = [(4, cls.env.user.id)]
        cls.company2 = cls.env["res.company"].create({"name": "Company 2"})
        cls.pms_property2 = cls.env["pms.property"].create(
            {
                "name": "Property 2",
                "company_id": cls.company2.id,
                "default_pricelist_id": cls.pricelist1.id,
            }
        )
        cls.pms_property2.user_ids = [(4, cls.env.user.id)]
        Pricelist = cls.env["product.pricelist"]
        common = {
            "availability_plan_id": cls.availability_plan1.id,
            "is_pms_available": True,
        }
        cls.shared = Pricelist.create(
            dict(common, name="Shared pricelist", company_id=False)
        )
        cls.own_company = Pricelist.create(
            dict(common, name="Company pricelist", company_id=cls.company1.id)
        )
        cls.own_property = Pricelist.create(
            dict(
                common,
                name="Property pricelist",
                company_id=cls.company1.id,
                pms_property_ids=[(6, 0, [cls.pms_property1.id])],
            )
        )

    def _service(self):
        collection = _PseudoCollection("pms.services", self.env)
        work = WorkContext(
            model_name="rest.service.registration", collection=collection
        )
        return work.component(usage="pricelists")

    def _listed(self, **params):
        search = self.env.datamodels["pms.pricelist.search"](**params)
        return {info.id for info in self._service().get_pricelists(search)}

    def test_unmarked_company_lists_shared_pricelists(self):
        """Without the mark nothing changes: the shared pricelist is listed."""
        listed = self._listed(pmsPropertyId=self.pms_property1.id)
        self.assertIn(self.shared.id, listed)
        self.assertIn(self.own_company.id, listed)
        self.assertIn(self.own_property.id, listed)

    def test_marked_company_hides_shared_pricelists(self):
        """With the mark only the company's and the hotel's own are listed."""
        self.company1.pms_own_pricelists_only = True
        listed = self._listed(pmsPropertyId=self.pms_property1.id)
        self.assertNotIn(self.shared.id, listed)
        self.assertIn(self.own_company.id, listed)
        self.assertIn(self.own_property.id, listed)

    def test_marked_company_with_property_list(self):
        """The same applies when the hotel comes in the list parameter."""
        self.company1.pms_own_pricelists_only = True
        listed = self._listed(pmsPropertyIds=[self.pms_property1.id])
        self.assertNotIn(self.shared.id, listed)
        self.assertIn(self.own_company.id, listed)

    def test_other_companies_are_not_affected(self):
        """A hotel of an unmarked company keeps the shared pricelists and
        never sees the pricelists of the marked company."""
        self.company1.pms_own_pricelists_only = True
        listed = self._listed(pmsPropertyId=self.pms_property2.id)
        self.assertIn(self.shared.id, listed)
        self.assertNotIn(self.own_property.id, listed)

    def test_mixed_companies_keep_shared_pricelists(self):
        """Asking for hotels of a marked and an unmarked company at once keeps
        the shared pricelists, which the unmarked one needs."""
        self.company1.pms_own_pricelists_only = True
        listed = self._listed(
            pmsPropertyIds=[self.pms_property1.id, self.pms_property2.id]
        )
        self.assertIn(self.shared.id, listed)
