# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""People type their login as they remember it. The letter case and the
spaces around it do not keep them out, as long as the login they mean is not in
doubt: an exact match always wins, and two logins that only differ in case are
never guessed between.
"""
from unittest.mock import patch

from jose import jwt

from odoo.tests import tagged

from odoo.addons.base_rest.controllers.main import _PseudoCollection
from odoo.addons.component.core import WorkContext
from odoo.addons.pms.tests.common import TestPms

IMAGE_URL_BUILDER = (
    "odoo.addons.pms_api_rest.services.pms_login_service.url_image_pms_api_rest"
)
PASSWORD = "supersecret"


@tagged("post_install", "-at_install")
class TestLoginCaseInsensitive(TestPms):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = cls._create_user("ana.garcia@example.org")
        cls.validator = cls.env["auth.jwt.validator"]._get_validator_by_name("api_pms")

    @classmethod
    def _create_user(cls, login, password=PASSWORD):
        return (
            cls.env["res.users"]
            .with_context(no_reset_password=True)
            .create(
                {
                    "name": login,
                    "login": login,
                    "password": password,
                    "company_id": cls.company1.id,
                    "company_ids": [(6, 0, [cls.company1.id])],
                    "pms_property_ids": [(6, 0, [cls.pms_property1.id])],
                    "pms_property_id": cls.pms_property1.id,
                }
            )
        )

    def _find(self, login):
        return self.env["res.users"]._pms_api_find_login_user(login)

    def _legacy_login(self, username, password=PASSWORD):
        collection = _PseudoCollection("pms.services", self.env)
        work = WorkContext(
            model_name="rest.service.registration", collection=collection
        )
        credentials = self.env.datamodels["pms.api.rest.user.input"](
            username=username, password=password
        )
        with patch(IMAGE_URL_BUILDER, return_value=""):
            return work.component(usage="login").login(credentials)

    def test_letter_case_and_spaces_are_ignored(self):
        self.assertEqual(self._find("Ana.Garcia@Example.ORG"), self.user)
        self.assertEqual(self._find("  ana.garcia@example.org \t"), self.user)

    def test_an_exact_match_wins(self):
        upper = self._create_user("ANA.GARCIA@EXAMPLE.ORG")
        self.assertEqual(self._find("ANA.GARCIA@EXAMPLE.ORG"), upper)
        self.assertEqual(self._find("ana.garcia@example.org"), self.user)

    def test_logins_that_only_differ_in_case_are_not_guessed(self):
        self._create_user("ANA.GARCIA@EXAMPLE.ORG")
        self.assertFalse(self._find("Ana.Garcia@example.org"))

    def test_wildcards_only_match_themselves(self):
        self.assertFalse(self._find("ana%"))
        self.assertFalse(self._find("ana_garcia@example.org"))
        self.assertFalse(self._find("%"))

    def test_inactive_users_are_not_found(self):
        self.user.active = False
        self.assertFalse(self._find("ANA.GARCIA@example.org"))

    def test_nothing_typed_finds_nobody(self):
        self.assertFalse(self._find("   "))
        self.assertFalse(self._find(""))

    def test_legacy_login_ignores_the_letter_case(self):
        answer = self._legacy_login(" Ana.Garcia@Example.org ")
        self.assertEqual(answer.userId, self.user.id)
        # The token carries the real login: it is resolved back to the user by
        # an exact match on every request.
        payload = jwt.get_unverified_claims(answer.token)
        self.assertEqual(payload["username"], self.user.login)
        self.assertEqual(
            self.validator._get_and_check_uid(payload),
            self.user.id,
        )
