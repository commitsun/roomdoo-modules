# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""An account required some steps at its next login uses no token of the PMS
APIs until it takes them, and the bulk actions only mark who can take them."""
from unittest.mock import patch

import werkzeug.exceptions

from odoo.tests import tagged

from odoo.addons.auth_jwt.exceptions import UnauthorizedInvalidToken
from odoo.addons.base_rest.controllers.main import _PseudoCollection
from odoo.addons.component.core import WorkContext
from odoo.addons.pms.tests.common import TestPms

IMAGE_URL_BUILDER = (
    "odoo.addons.pms_api_rest.services.pms_login_service.url_image_pms_api_rest"
)
PASSWORD = "supersecret"
ACTIONS = {
    "pms_api_rest.action_res_users_require_password_renewal": (
        "pms_api_renew_password"
    ),
    "pms_api_rest.action_res_users_require_strong_password": (
        "pms_api_strong_password"
    ),
    "pms_api_rest.action_res_users_require_two_factor": ("pms_api_require_two_factor"),
}


@tagged("post_install", "-at_install")
class TestRequiredAccessSteps(TestPms):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.employee = cls._create_user("employee@example.org")
        cls.colleague = cls._create_user("colleague@example.org")
        cls.api_client = cls._create_user(
            "channel@example.org",
            groups_id=[(6, 0, [cls.env.ref("base.group_portal").id])],
            pms_api_client=True,
        )
        # Whoever runs the actions: an administrator of the same company.
        cls.admin = cls._create_user(
            "admin@example.org",
            groups_id=[
                (
                    6,
                    0,
                    [
                        cls.env.ref("base.group_user").id,
                        cls.env.ref("base.group_system").id,
                    ],
                )
            ],
        )
        cls.validator = cls.env["auth.jwt.validator"]._get_validator_by_name("api_pms")

    @classmethod
    def _create_user(cls, login, **values):
        values.update(
            {
                "name": login,
                "login": login,
                "password": PASSWORD,
                "company_id": cls.company1.id,
                "company_ids": [(6, 0, [cls.company1.id])],
                "pms_property_ids": [(6, 0, [cls.pms_property1.id])],
                "pms_property_id": cls.pms_property1.id,
            }
        )
        return cls.env["res.users"].with_context(no_reset_password=True).create(values)

    def _login(self, user, password=PASSWORD):
        collection = _PseudoCollection("pms.services", self.env)
        work = WorkContext(
            model_name="rest.service.registration", collection=collection
        )
        credentials = self.env.datamodels["pms.api.rest.user.input"](
            username=user.login, password=password
        )
        with patch(IMAGE_URL_BUILDER, return_value=""):
            return work.component(usage="login").login(credentials)

    def _check_uid(self, user):
        return self.validator._get_and_check_uid({"username": user.login})

    def test_a_token_stops_working_when_steps_are_required(self):
        self.assertTrue(self._login(self.employee).token)
        self.assertEqual(self._check_uid(self.employee), self.employee.id)

        self.employee.pms_api_renew_password = True

        with self.assertRaises(UnauthorizedInvalidToken):
            self._check_uid(self.employee)
        # Nobody else is affected.
        self.assertEqual(self._check_uid(self.colleague), self.colleague.id)

    def test_the_login_refuses_any_credential_while_steps_are_pending(self):
        api_key = (
            self.env["res.users.apikeys"]
            .with_user(self.employee)
            ._generate(None, "integration")
        )
        self.employee.pms_api_require_two_factor = True

        for credential in (PASSWORD, api_key):
            with self.subTest(api_key=credential == api_key):
                with self.assertRaises(werkzeug.exceptions.Unauthorized):
                    self._login(self.employee, credential)

    def test_the_bulk_actions_only_mark_who_can_take_the_steps(self):
        users = self.employee | self.colleague | self.api_client | self.admin
        for xmlid, field in ACTIONS.items():
            with self.subTest(action=xmlid):
                self.env.ref(xmlid).with_user(self.admin).with_context(
                    active_model="res.users", active_ids=users.ids
                ).run()

                self.assertEqual(users.filtered(field), self.employee | self.colleague)

    def test_whoever_can_take_the_steps(self):
        users = self.employee | self.api_client | self.admin

        markable = users.with_user(self.admin)._pms_api_steps_can_be_required()

        self.assertEqual(markable, self.employee)
