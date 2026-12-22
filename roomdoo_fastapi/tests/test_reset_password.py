"""Asking for a password reset link, and using it.

The answer is always the same, so that nobody learns from it which accounts
exist. Behind it, as in Odoo's own reset: the login must match exactly, failing
that the email (in any letter case), and nothing is sent when several accounts
match; every request makes a new link that lasts 15 minutes. On top of Odoo, a
user gets a limited number of mails per hour, and administrators get none.
"""
from datetime import timedelta

from fastapi import status

from odoo import fields

from odoo.addons.mail.tests.common import MockEmail
from odoo.addons.pms_api_rest.models.res_users import API_ACCESS_ENFORCE_PARAM
from odoo.addons.pms_fastapi.tests.common import CommonTestPmsApi

from ..routers.user import (
    RESET_PASSWORD_MAX_MAILS,
    RESET_PASSWORD_VALIDITY,
    RESET_PASSWORD_WINDOW,
)

APP_URL = "https://app.example.org"
ROUTER_LOGGER = "odoo.addons.roomdoo_fastapi.routers.user"


class TestResetPassword(CommonTestPmsApi, MockEmail):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["ir.config_parameter"].sudo().set_param("roomdoo_app_url", APP_URL)
        cls.env["ir.config_parameter"].sudo().set_param(
            "auth_signup.reset_password", "True"
        )
        cls.colleague = (
            cls.env["res.users"]
            .with_context(no_reset_password=True)
            .create(
                {
                    "name": "Colleague",
                    "login": "colleague",
                    "password": "supersecret",
                    # Same email as the test user, written in another case.
                    "email": "TEST@example.org",
                }
            )
        )

    def _ask(self, identifier):
        with self._create_test_client() as test_client:
            response = test_client.post(
                "/send-mail-reset-password", json={"email": identifier}
            )
        self.assertEqual(
            response.status_code, status.HTTP_204_NO_CONTENT, response.text
        )

    def _reset(self, token, password="a-brand-new-one"):
        with self._create_test_client() as test_client:
            return test_client.patch(
                "/reset-password",
                json={"resetToken": token, "newPassword": password},
            )

    def _mails_to(self, user):
        return self._new_mails.filtered(
            lambda mail: mail.model == "res.users" and mail.res_id == user.id
        )

    def _recipient(self, identifier):
        helper = self.env["pms_api.user_router.helper"].new()
        return helper._password_reset_user(identifier)

    def _token(self, user):
        return user.partner_id.sudo().signup_token

    # Who gets the link

    def test_found_by_exact_login_or_by_email_in_any_case(self):
        self.colleague.email = "colleague@example.org"
        self.assertEqual(self._recipient("colleague"), self.colleague)
        self.assertEqual(self._recipient(" Colleague@Example.ORG "), self.colleague)

    def test_the_login_must_match_exactly(self):
        self.colleague.email = "colleague@example.org"
        self.assertFalse(self._recipient("COLLEAGUE"))
        self.assertFalse(self._recipient(" colleague"))

    def test_an_email_shared_by_several_accounts_sends_nothing(self):
        tokens = [self._token(user) for user in self.test_user | self.colleague]
        with self.mock_mail_gateway():
            self._ask("test@example.org")
        self.assertFalse(self._new_mails)
        self.assertEqual(
            [self._token(user) for user in self.test_user | self.colleague], tokens
        )

    def test_the_login_still_works_when_the_email_is_shared(self):
        with self.mock_mail_gateway():
            self._ask("colleague")
        self.assertEqual(len(self._mails_to(self.colleague)), 1)
        self.assertFalse(self._mails_to(self.test_user))

    def test_only_active_users_who_can_enter_the_pms(self):
        self.colleague.active = False
        self.assertEqual(self._recipient("test@example.org"), self.test_user)
        self.env["ir.config_parameter"].sudo().set_param(API_ACCESS_ENFORCE_PARAM, "1")
        self.test_user.write(
            {"groups_id": [(6, 0, [self.env.ref("base.group_portal").id])]}
        )
        with self.assertLogs("odoo.addons.pms_api_rest.models.res_users", "WARNING"):
            self.assertFalse(self._recipient("test@example.org"))

    def test_no_link_for_an_administrator(self):
        admin = self.env.ref("base.user_admin")
        token = self._token(admin)
        with self.mock_mail_gateway():
            self._ask(admin.login)
        self.assertFalse(self._new_mails)
        self.assertEqual(self._token(admin), token)

    def test_unknown_email_gets_the_same_answer(self):
        with self.mock_mail_gateway():
            self._ask("nobody@example.org")
        self.assertFalse(self._new_mails)

    # When a link goes out at all

    def test_no_mail_while_password_reset_is_disabled(self):
        self.env["ir.config_parameter"].sudo().set_param(
            "auth_signup.reset_password", "False"
        )
        with self.mock_mail_gateway():
            self._ask("colleague")
        self.assertFalse(self._new_mails)
        self.assertFalse(self._token(self.colleague))

    def test_no_mail_without_the_address_of_the_app(self):
        self.env["ir.config_parameter"].sudo().set_param("roomdoo_app_url", "False")
        with self.mock_mail_gateway(), self.assertLogs(ROUTER_LOGGER, "WARNING"):
            self._ask("colleague")
        self.assertFalse(self._new_mails)

    def test_the_mail_is_queued_and_the_queue_woken_up(self):
        """The answer does not wait for the mail server, which would take
        longer for an account that exists."""
        queue = self.env.ref("mail.ir_cron_mail_scheduler_action")
        with self.mock_mail_gateway():
            self._ask("colleague")
        mail = self._mails_to(self.colleague)
        self.assertEqual(mail.state, "outgoing")
        self.assertFalse(self._mails)
        self.assertTrue(
            self.env["ir.cron.trigger"].search([("cron_id", "=", queue.id)])
        )

    # The link

    def test_a_reset_asked_by_login_works_end_to_end(self):
        with self.mock_mail_gateway():
            self._ask("colleague")
        token = self._token(self.colleague)
        self.assertIn(
            f"{APP_URL}/reset-password?token={token}",
            self._mails_to(self.colleague).body_html,
        )
        response = self._reset(token)
        self.assertEqual(
            response.status_code, status.HTTP_204_NO_CONTENT, response.text
        )
        self.colleague.with_user(self.colleague)._check_credentials(
            "a-brand-new-one", {"interactive": True}
        )

    def test_every_request_replaces_the_link(self):
        with self.mock_mail_gateway():
            self._ask("colleague")
            first = self._token(self.colleague)
            self._ask("colleague")
        self.assertNotEqual(self._token(self.colleague), first)
        response = self._reset(first)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_the_link_lasts_its_validity(self):
        before = fields.Datetime.now()
        with self.mock_mail_gateway():
            self._ask("colleague")
        expiration = self.colleague.partner_id.sudo().signup_expiration
        self.assertGreaterEqual(expiration, before + RESET_PASSWORD_VALIDITY)
        self.assertLess(
            expiration, before + RESET_PASSWORD_VALIDITY + timedelta(minutes=1)
        )

    def test_a_reset_ends_the_open_sessions(self):
        with self._create_test_client() as test_client:
            self._login(test_client)
        self.assertTrue(self.test_user.fastapi_refresh_token_ids)
        with self.mock_mail_gateway():
            self._ask("test_pms_api")
        response = self._reset(self._token(self.test_user))
        self.assertEqual(
            response.status_code, status.HTTP_204_NO_CONTENT, response.text
        )
        self.assertFalse(self.test_user.fastapi_refresh_token_ids)

    # How many mails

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
            self._ask("colleague")
            self._ask("test_pms_api")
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
