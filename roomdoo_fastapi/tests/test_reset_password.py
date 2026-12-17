"""Asking for a password reset link.

The answer is always the same, so that nobody learns from it which accounts
exist. Behind it: the user is found by email or login in any letter case, every
user sharing an email gets a link of its own, a link still valid is sent again
rather than replaced, and a user gets a limited number of mails per hour.
"""
from datetime import timedelta
from unittest.mock import patch

from fastapi import status

from odoo import fields

from odoo.addons.mail.tests.common import MockEmail
from odoo.addons.pms_api_rest.models.res_users import API_ACCESS_ENFORCE_PARAM
from odoo.addons.pms_fastapi.tests.common import CommonTestPmsApi

from ..models.res_users import (
    RESET_PASSWORD_MAX_MAILS,
    RESET_PASSWORD_VALIDITY,
    RESET_PASSWORD_WINDOW,
)

APP_URL = "https://app.example.org"
MODEL_LOGGER = "odoo.addons.roomdoo_fastapi.models.res_users"


class TestResetPassword(CommonTestPmsApi, MockEmail):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["ir.config_parameter"].sudo().set_param("roomdoo_app_url", APP_URL)
        cls.colleague = cls.env["res.users"].create(
            {
                "name": "Colleague",
                "login": "colleague",
                "password": "supersecret",
                # Same email as the test user, written in another case.
                "email": "TEST@example.org",
            }
        )
        # The texts checked below are the English ones.
        cls.env["res.lang"]._activate_lang("en_US")
        (cls.test_user | cls.colleague).write({"lang": "en_US"})

    def _ask(self, identifier):
        with self._create_test_client() as test_client:
            response = test_client.post(
                "/send-mail-reset-password", json={"email": identifier}
            )
        self.assertEqual(
            response.status_code, status.HTTP_204_NO_CONTENT, response.text
        )

    def _mails_to(self, user):
        return self._new_mails.filtered(
            lambda mail: mail.model == "res.users" and mail.res_id == user.id
        )

    def _recipients(self, identifier):
        return self.env["res.users"]._pms_reset_password_recipients(identifier)

    def _token(self, user):
        return user.partner_id.sudo().signup_token

    # Rule 1: the user is found by email or login, in any letter case.

    def test_found_by_email_or_login_in_any_case(self):
        self.assertEqual(self._recipients("colleague "), self.colleague)
        self.assertEqual(self._recipients("  TEST_pms_API"), self.test_user)
        self.assertEqual(
            self._recipients(" Test@Example.ORG "), self.test_user | self.colleague
        )

    def test_wildcards_only_match_themselves(self):
        self.assertFalse(self._recipients("%@example.org"))
        self.assertFalse(self._recipients("test_pms_ap_"))
        self.assertFalse(self._recipients("   "))

    def test_only_active_users_who_can_enter_the_pms(self):
        self.colleague.active = False
        self.assertEqual(self._recipients("test@example.org"), self.test_user)
        self.env["ir.config_parameter"].sudo().set_param(API_ACCESS_ENFORCE_PARAM, "1")
        self.test_user.write(
            {"groups_id": [(6, 0, [self.env.ref("base.group_portal").id])]}
        )
        with self.assertLogs("odoo.addons.pms_api_rest.models.res_users", "WARNING"):
            self.assertFalse(self._recipients("test@example.org"))

    def test_a_reset_asked_by_login_works_end_to_end(self):
        with self.mock_mail_gateway():
            self._ask(" COLLEAGUE ")
        self.assertEqual(len(self._mails_to(self.colleague)), 1)
        with self._create_test_client() as test_client:
            response = test_client.patch(
                "/reset-password",
                json={
                    "resetToken": self._token(self.colleague),
                    "newPassword": "a-brand-new-one",
                },
            )
            self.assertEqual(
                response.status_code, status.HTTP_204_NO_CONTENT, response.text
            )
        self.colleague.with_user(self.colleague)._check_credentials(
            "a-brand-new-one", {"interactive": True}
        )

    def test_unknown_email_gets_the_same_answer(self):
        with self.mock_mail_gateway():
            self._ask("nobody@example.org")
        self.assertFalse(self._new_mails)

    # Rule 2: users sharing an email each get a link of their own.

    def test_each_user_sharing_the_email_gets_its_own_link(self):
        with self.mock_mail_gateway():
            self._ask("test@example.org")
        for user in self.test_user | self.colleague:
            mail = self._mails_to(user)
            self.assertEqual(len(mail), 1)
            self.assertIn(f"token={self._token(user)}", mail.body_html)
            self.assertIn(f"<strong>{user.login}</strong>", mail.body_html)
        self.assertNotEqual(self._token(self.test_user), self._token(self.colleague))

    def test_a_failing_user_does_not_stop_the_others(self):
        Users = type(self.env["res.users"])
        original = Users._pms_reset_password_token
        test_user = self.test_user

        def broken_for_one(user, now):
            if user == test_user:
                raise ValueError("broken")
            return original(user, now)

        with self.mock_mail_gateway(), patch.object(
            Users,
            "_pms_reset_password_token",
            autospec=True,
            side_effect=broken_for_one,
        ), self.assertLogs(MODEL_LOGGER, "ERROR"):
            self._ask("test@example.org")
        self.assertFalse(self._mails_to(self.test_user))
        self.assertEqual(len(self._mails_to(self.colleague)), 1)

    # Rule 3: a link still valid is sent again, and the mail says the time left.

    def test_a_valid_link_is_sent_again(self):
        self.assertEqual(RESET_PASSWORD_VALIDITY, timedelta(hours=1))
        with self.mock_mail_gateway():
            self._ask("colleague")
            token = self._token(self.colleague)
            expiration = self.colleague.partner_id.sudo().signup_expiration
            self._ask("colleague")
        self.assertEqual(self._token(self.colleague), token)
        self.assertEqual(self.colleague.partner_id.sudo().signup_expiration, expiration)
        mails = self._mails_to(self.colleague)
        self.assertEqual(len(mails), 2)
        for mail in mails:
            self.assertIn(f"token={token}", mail.body_html)

    def test_the_mail_tells_the_time_left(self):
        with self.mock_mail_gateway():
            self._ask("colleague")
        self.assertIn("expires in 60 minutes", self._mails_to(self.colleague).body_html)
        self.colleague.partner_id.sudo().signup_expiration = (
            fields.Datetime.now() + timedelta(minutes=20)
        )
        with self.mock_mail_gateway():
            self._ask("colleague")
        self.assertIn("expires in 20 minutes", self._mails_to(self.colleague).body_html)

    def test_an_expired_link_is_replaced(self):
        with self.mock_mail_gateway():
            self._ask("colleague")
        partner = self.colleague.partner_id.sudo()
        old_token = partner.signup_token
        partner.signup_expiration = fields.Datetime.now() - timedelta(minutes=1)
        with self.mock_mail_gateway():
            self._ask("colleague")
        self.assertNotEqual(partner.signup_token, old_token)
        self.assertGreater(
            partner.signup_expiration, fields.Datetime.now() + timedelta(minutes=59)
        )

    # Rule 4: a limited number of mails per user and hour, with no other answer.

    def test_mails_stop_at_the_limit_without_another_answer(self):
        with self.mock_mail_gateway():
            for _attempt in range(RESET_PASSWORD_MAX_MAILS + 2):
                self._ask("colleague")
        self.assertEqual(len(self._mails_to(self.colleague)), RESET_PASSWORD_MAX_MAILS)

    def test_the_limit_is_per_user(self):
        self.colleague.sudo().write(
            {
                "reset_password_window_start": fields.Datetime.now(),
                "reset_password_mail_count": RESET_PASSWORD_MAX_MAILS,
            }
        )
        with self.mock_mail_gateway():
            self._ask("test@example.org")
        self.assertFalse(self._mails_to(self.colleague))
        self.assertEqual(len(self._mails_to(self.test_user)), 1)

    def test_the_limit_opens_again_once_the_window_is_over(self):
        self.colleague.sudo().write(
            {
                "reset_password_window_start": fields.Datetime.now()
                - RESET_PASSWORD_WINDOW
                - timedelta(minutes=1),
                "reset_password_mail_count": RESET_PASSWORD_MAX_MAILS,
            }
        )
        with self.mock_mail_gateway():
            self._ask("colleague")
        self.assertEqual(len(self._mails_to(self.colleague)), 1)
        self.assertEqual(self.colleague.sudo().reset_password_mail_count, 1)

    def test_no_mail_without_the_address_of_the_app(self):
        self.env["ir.config_parameter"].sudo().set_param("roomdoo_app_url", "False")
        with self.mock_mail_gateway(), self.assertLogs(MODEL_LOGGER, "WARNING"):
            self._ask("colleague")
        self.assertFalse(self._new_mails)
