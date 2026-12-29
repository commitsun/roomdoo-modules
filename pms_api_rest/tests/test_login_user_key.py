# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""A platform that logs in on behalf of a user can hold a key instead of the
user's password. The key opens the PMS API login only, and only from the
addresses it is tied to, so the user can change the password or add a second
factor without breaking the platform, and a leaked key is useless elsewhere.
"""
import base64
import os
import secrets
from unittest.mock import patch

import werkzeug.exceptions

from odoo.exceptions import AccessDenied, ValidationError
from odoo.tests import tagged

from odoo.addons.base_rest.controllers.main import _PseudoCollection
from odoo.addons.component.core import WorkContext
from odoo.addons.pms.tests.common import TestPms

IMAGE_URL_BUILDER = (
    "odoo.addons.pms_api_rest.services.pms_login_service.url_image_pms_api_rest"
)
REMOTE_ADDRESS = (
    "odoo.addons.pms_api_rest.services.pms_login_service."
    "PmsLoginService._remote_address"
)
PLATFORM = "203.0.113.10"


@tagged("post_install", "-at_install")
class TestLoginUserKey(TestPms):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        vals = {
            "company_id": cls.company1.id,
            "company_ids": [(6, 0, [cls.company1.id])],
            "pms_property_ids": [(6, 0, [cls.pms_property1.id])],
            "pms_property_id": cls.pms_property1.id,
        }
        cls.agent = cls.env["res.users"].create(
            dict(vals, name="Agent", login="agent@example.org", password="supersecret")
        )
        cls.other = cls.env["res.users"].create(
            dict(vals, name="Other", login="other@example.org", password="othersecret")
        )
        cls.Keys = cls.env["pms.api.user.key"].sudo()
        cls.key = secrets.token_hex(20)
        cls.stored = cls.Keys._add(cls.agent, "Platform", cls.key, PLATFORM)

    def _login(self, password, address=PLATFORM, login="agent@example.org"):
        collection = _PseudoCollection("pms.services", self.env)
        work = WorkContext(
            model_name="rest.service.registration", collection=collection
        )
        credentials = self.env.datamodels["pms.api.rest.user.input"](
            username=login, password=password
        )
        with patch(IMAGE_URL_BUILDER, return_value=""), patch(
            REMOTE_ADDRESS, return_value=address
        ):
            return work.component(usage="login").login(credentials)

    def test_the_password_still_logs_in(self):
        self.assertEqual(self._login("supersecret").userId, self.agent.id)

    def test_the_key_logs_in_from_its_address(self):
        result = self._login(self.key)
        self.assertTrue(result.token)
        self.assertEqual(result.userId, self.agent.id)

    def test_the_key_logs_in_from_a_range(self):
        key = secrets.token_hex(20)
        self.Keys._add(self.agent, "Platform range", key, "198.51.100.0/28")
        self.assertEqual(self._login(key, "198.51.100.7").userId, self.agent.id)

    def test_the_key_logs_in_from_an_ipv4_mapped_address(self):
        self.assertEqual(
            self._login(self.key, "::ffff:" + PLATFORM).userId, self.agent.id
        )

    def test_the_key_is_refused_from_another_address_and_logged(self):
        with self.assertLogs(
            "odoo.addons.pms_api_rest.models.pms_api_user_key", "WARNING"
        ) as logs:
            with self.assertRaises(werkzeug.exceptions.Unauthorized):
                self._login(self.key, "192.0.2.1")
        self.assertIn("192.0.2.1", logs.output[0])
        self.assertIn("agent@example.org", logs.output[0])

    def test_the_key_is_refused_without_an_address(self):
        with self.assertRaises(werkzeug.exceptions.Unauthorized):
            self._login(self.key, None)

    def test_the_key_of_one_user_does_not_open_another(self):
        with self.assertRaises(werkzeug.exceptions.Unauthorized):
            self._login(self.key, login="other@example.org")

    def test_a_removed_key_is_refused(self):
        self.stored.unlink()
        with self.assertRaises(werkzeug.exceptions.Unauthorized):
            self._login(self.key)

    def test_a_new_password_does_not_break_the_key(self):
        self.agent.password = "a-new-password"
        self.assertEqual(self._login(self.key).userId, self.agent.id)

    def test_an_account_with_a_second_factor_logs_in_with_the_key(self):
        self.agent.sudo().totp_secret = base64.b32encode(os.urandom(20)).decode()
        with self.assertRaises(werkzeug.exceptions.Unauthorized):
            self._login("supersecret")
        self.assertEqual(self._login(self.key).userId, self.agent.id)

    def test_the_key_is_no_credential_anywhere_else(self):
        """The app login and RPC check credentials this way: the key fails."""
        with self.assertRaises(AccessDenied):
            self.agent.with_user(self.agent)._check_credentials(
                self.key, {"interactive": False}
            )

    def test_a_key_needs_an_address(self):
        with self.assertRaises(ValidationError):
            self.Keys._add(self.agent, "No address", secrets.token_hex(20), "")

    def test_a_key_cannot_be_tied_to_a_wide_network(self):
        for network in ("0.0.0.0/0", "10.0.0.0/8", "2001:db8::/32"):
            with self.assertRaises(ValidationError):
                self.Keys._add(self.agent, "Wide", secrets.token_hex(20), network)

    def test_a_key_needs_valid_addresses(self):
        with self.assertRaises(ValidationError):
            self.Keys._add(self.agent, "Bad", secrets.token_hex(20), "not-an-ip")

    def test_a_short_or_non_hexadecimal_key_is_refused(self):
        for key in ("abc123", "z" * 40):
            with self.assertRaises(ValidationError):
                self.Keys._add(self.agent, "Weak", key, PLATFORM)

    def test_only_the_hash_is_stored(self):
        self.env.cr.execute(
            "SELECT key FROM pms_api_user_key WHERE id = %s", [self.stored.id]
        )
        self.assertNotEqual(self.env.cr.fetchone()[0], self.key)
