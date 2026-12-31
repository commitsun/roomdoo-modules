# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""The pricing and restriction endpoints write ``product.pricelist.item`` and
``pms.availability.plan.rule`` with ``sudo()``, so neither ``ir.model.access``
nor the record rules ever run: any account holding a ``jwt_api_pms`` token
could change real selling prices and restrictions, portal accounts included.

Writes stay with internal users, the integration clients (portal accounts by
construction) and the portal accounts of the hotel staff that manage prices,
told by their PMS role.
"""

from odoo.exceptions import AccessDenied
from odoo.tests import tagged

from odoo.addons.base_rest.controllers.main import _PseudoCollection
from odoo.addons.component.core import WorkContext
from odoo.addons.pms.tests.common import TestPms


@tagged("post_install", "-at_install")
class TestPortalWriteGuard(TestPms):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.internal_user = cls.env["res.users"].create(
            {
                "name": "Guard Internal",
                "login": "guard_internal",
                "groups_id": [(6, 0, [cls.env.ref("base.group_user").id])],
            }
        )
        cls.portal_user = cls.env["res.users"].create(
            {
                "name": "Guard Portal",
                "login": "guard_portal",
                "groups_id": [(6, 0, [cls.env.ref("base.group_portal").id])],
            }
        )
        # The channel manager and the other integrations authenticate as
        # portal accounts, so the guard must let them through.
        cls.api_client_user = cls.env["res.users"].create(
            {
                "name": "Guard Api Client",
                "login": "guard_api_client",
                "groups_id": [(6, 0, [cls.env.ref("base.group_portal").id])],
                "pms_api_client": True,
            }
        )
        cls.portal_users_by_role = {
            role: cls.env["res.users"].create(
                {
                    "name": "Guard Portal %s" % role,
                    "login": "guard_portal_%s" % role,
                    "groups_id": [(6, 0, [cls.env.ref("base.group_portal").id])],
                    "pms_api_user_role": role,
                }
            )
            for role in ("receptionist", "manager", "revenue", "administration")
        }

    def _service(self, usage, user):
        collection = _PseudoCollection("pms.services", self.env(user=user))
        work = WorkContext(
            model_name="rest.service.registration", collection=collection
        )
        return work.component(usage=usage)

    def _write_prices(self, user):
        """Run the pricing write path with an empty payload.

        The guard runs before anything else, so an empty payload tells the
        two cases apart: refused accounts raise, allowed ones no-op.
        """
        service = self._service("pricelists", user)
        service._create_or_update_pricelist_items(
            self.env.datamodels["pms.pricelist.items.info"](pricelistItems=[])
        )

    def _write_rules(self, user):
        service = self._service("availability-plans", user)
        service._create_or_update_avail_plan_rules(
            self.env.datamodels["pms.availability.plan.rules.info"](
                availabilityPlanRules=[]
            )
        )

    def test_portal_user_cannot_write_prices(self):
        with self.assertRaises(AccessDenied):
            self._write_prices(self.portal_user)

    def test_portal_user_cannot_write_restrictions(self):
        with self.assertRaises(AccessDenied):
            self._write_rules(self.portal_user)

    def test_internal_user_can_write_prices(self):
        self._write_prices(self.internal_user)

    def test_internal_user_can_write_restrictions(self):
        self._write_rules(self.internal_user)

    def test_api_client_can_write_prices(self):
        self._write_prices(self.api_client_user)

    def test_api_client_can_write_restrictions(self):
        self._write_rules(self.api_client_user)

    def test_portal_price_managers_can_write(self):
        """Portal managers and revenue staff write prices and restrictions."""
        for role in ("manager", "revenue"):
            user = self.portal_users_by_role[role]
            with self.subTest(role=role):
                self._write_prices(user)
                self._write_rules(user)

    def test_portal_other_roles_cannot_write(self):
        """Any other portal role is refused, on both write paths."""
        for role in ("receptionist", "administration"):
            user = self.portal_users_by_role[role]
            with self.subTest(role=role, path="prices"):
                with self.assertRaises(AccessDenied):
                    self._write_prices(user)
            with self.subTest(role=role, path="restrictions"):
                with self.assertRaises(AccessDenied):
                    self._write_rules(user)

    def test_internal_user_role_does_not_matter(self):
        """An internal receptionist keeps writing, as before the roles."""
        self.internal_user.pms_api_user_role = "receptionist"
        self._write_prices(self.internal_user)
        self._write_rules(self.internal_user)
