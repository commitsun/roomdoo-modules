"""What happens to a login taking its required steps when the account changes
under it, and to the sessions an account already had when it is marked."""
from types import SimpleNamespace

from fastapi import status

from odoo.service import security

from odoo.addons.auth_jwt.exceptions import UnauthorizedInvalidToken
from odoo.addons.pms_fastapi.tests.common import CommonTestPmsApi

from .test_login_required_steps import (
    LOGIN,
    NEW_PASSWORD,
    PASSWORD_STEP,
    STRONG_PASSWORD,
    TWO_FACTOR_STEP,
    WEAK_PASSWORD,
    _code,
)

START_OVER = "/errors/mfa-too-many-attempts"
STEPS_COOKIE = "pms_steps"
DEVICE_COOKIE = "pms_td"


class TestRequiredStepsLifecycle(CommonTestPmsApi):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.validator = cls.env["auth.jwt.validator"]._get_validator_by_name("api_pms")
        cls.Challenge = cls.env["pms.fastapi.access.challenge"].sudo()

    def _post_login(self, test_client, password=WEAK_PASSWORD):
        return test_client.post(
            "/login", json={"username": LOGIN, "password": password}
        )

    def _mark(self, **flags):
        self.test_user.sudo().write(flags)

    def _type(self, response, status_code=status.HTTP_401_UNAUTHORIZED):
        self.assertEqual(response.status_code, status_code, response.text)
        return response.json()["type"]

    def _assert_started_over(self, response, test_client):
        """A login to start over, and nothing to work with until then."""
        self.assertEqual(self._type(response), START_OVER)
        self.assertNotIn(self.validator.cookie_name, response.cookies)
        self.assertEqual(
            test_client.get("/agencies").status_code, status.HTTP_401_UNAUTHORIZED
        )

    def _assert_password(self, password):
        self.test_user.with_user(self.test_user)._check_credentials(
            password, {"interactive": True}
        )

    def _enable_totp(self):
        secret = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
        self.test_user.sudo().totp_secret = secret
        return secret

    # A change of credentials closes the logins taking their steps.

    def _assert_change_closes_the_steps(self, change):
        self._mark(pms_api_renew_password=True)
        with self._create_test_client() as test_client:
            self.assertEqual(self._type(self._post_login(test_client)), PASSWORD_STEP)

            change()

            response = test_client.post(
                "/login/password", json={"newPassword": NEW_PASSWORD}
            )

            self._assert_started_over(response, test_client)
        self.assertFalse(self.Challenge.search([("user_id", "=", self.test_user.id)]))

    def test_a_reset_by_email_closes_the_steps(self):
        partner = self.test_user.partner_id.sudo()
        partner.signup_prepare(signup_type="reset")

        def reset():
            self.env["res.users"].sudo().signup(
                {"password": STRONG_PASSWORD}, partner.signup_token
            )

        self._assert_change_closes_the_steps(reset)
        self._assert_password(STRONG_PASSWORD)

    def test_a_password_set_by_an_administrator_closes_the_steps(self):
        def set_password():
            wizard = self.env["change.password.wizard"].create(
                {
                    "user_ids": [
                        (
                            0,
                            0,
                            {
                                "user_id": self.test_user.id,
                                "user_login": LOGIN,
                                "new_passwd": STRONG_PASSWORD,
                            },
                        )
                    ]
                }
            )
            wizard.change_password_button()

        self._assert_change_closes_the_steps(set_password)
        self._assert_password(STRONG_PASSWORD)

    def test_a_change_of_password_closes_the_steps(self):
        def change_password():
            self.env["res.users"].with_user(self.test_user).change_password(
                WEAK_PASSWORD, STRONG_PASSWORD
            )

        self._assert_change_closes_the_steps(change_password)
        self._assert_password(STRONG_PASSWORD)

    def test_archiving_the_account_closes_the_steps(self):
        def archive():
            self.test_user.sudo().active = False

        self._assert_change_closes_the_steps(archive)
        # The password written by nobody: still the one it had.
        self._assert_password(WEAK_PASSWORD)

    def test_a_second_factor_set_up_elsewhere_closes_the_steps(self):
        self._mark(pms_api_require_two_factor=True)
        with self._create_test_client() as stale, self._create_test_client() as own:
            self.assertEqual(self._type(self._post_login(stale)), TWO_FACTOR_STEP)
            self.assertEqual(self._type(self._post_login(own)), TWO_FACTOR_STEP)
            secret = own.get("/login/two-factor").json()["secret"]
            enabled = own.post("/login/two-factor", json={"code": _code(secret)})
            self.assertEqual(enabled.status_code, status.HTTP_204_NO_CONTENT)

            # Whatever step it asks for, the other login gets no session
            # without the code of the factor that is on now.
            renewal = stale.post("/login/password", json={"newPassword": NEW_PASSWORD})
            self._assert_started_over(renewal, stale)
            offer = stale.get("/login/two-factor")
            self._assert_started_over(offer, stale)
        self._assert_password(WEAK_PASSWORD)

    def test_a_password_renewed_elsewhere_closes_the_steps(self):
        self._mark(pms_api_renew_password=True)
        with self._create_test_client() as stale, self._create_test_client() as own:
            self.assertEqual(self._type(self._post_login(stale)), PASSWORD_STEP)
            self.assertEqual(self._type(self._post_login(own)), PASSWORD_STEP)
            renewed = own.post("/login/password", json={"newPassword": NEW_PASSWORD})
            self.assertEqual(renewed.status_code, status.HTTP_204_NO_CONTENT)

            response = stale.post(
                "/login/password", json={"newPassword": STRONG_PASSWORD}
            )

            self._assert_started_over(response, stale)
        self._assert_password(NEW_PASSWORD)

    def test_a_new_password_closes_the_logins_waiting_for_their_code(self):
        secret = self._enable_totp()
        with self._create_test_client() as test_client:
            self.assertEqual(
                self._type(self._post_login(test_client)), "/errors/mfa-required"
            )

            self.test_user.sudo().password = STRONG_PASSWORD
            response = test_client.post(
                "/login/mfa", json={"code": _code(secret), "remember": False}
            )

            self._assert_started_over(response, test_client)

    # A step asked for out of order.

    def test_a_two_factor_setup_no_longer_required_opens_no_session(self):
        self._mark(pms_api_require_two_factor=True)
        with self._create_test_client() as test_client:
            self._post_login(test_client)
            self._mark(pms_api_require_two_factor=False)

            offer = test_client.get("/login/two-factor")

            self._assert_started_over(offer, test_client)
            self.assertFalse(
                self.Challenge.search([("user_id", "=", self.test_user.id)])
            )
            activation = test_client.post("/login/two-factor", json={"code": "123456"})
            self.assertEqual(self._type(activation), START_OVER)
            # The next login needs nothing else.
            self._login(test_client)
        self.assertFalse(self.test_user.sudo().totp_enabled)

    def test_a_renewal_no_longer_required_does_not_change_the_password(self):
        self._mark(pms_api_renew_password=True)
        with self._create_test_client() as test_client:
            self._post_login(test_client)
            self._mark(pms_api_renew_password=False)

            response = test_client.post(
                "/login/password", json={"newPassword": NEW_PASSWORD}
            )

            self._assert_started_over(response, test_client)
        self._assert_password(WEAK_PASSWORD)

    def test_a_renewal_out_of_order_starts_over(self):
        # Never the next step: the app would count the password as changed.
        self._mark(pms_api_renew_password=True, pms_api_require_two_factor=True)
        with self._create_test_client() as test_client:
            self._post_login(test_client)
            self._mark(pms_api_renew_password=False)

            response = test_client.post(
                "/login/password", json={"newPassword": NEW_PASSWORD}
            )

            self._assert_started_over(response, test_client)
            self.assertNotIn(STEPS_COOKIE, test_client.cookies)
            self.assertFalse(
                self.Challenge.search([("user_id", "=", self.test_user.id)])
            )
            # The next login asks for what is still missing.
            self.assertEqual(self._type(self._post_login(test_client)), TWO_FACTOR_STEP)
        self._assert_password(WEAK_PASSWORD)

    def test_a_two_factor_setup_out_of_order_starts_over(self):
        self._mark(pms_api_require_two_factor=True)
        with self._create_test_client() as test_client:
            self._post_login(test_client)
            self._mark(pms_api_renew_password=True)

            offer = test_client.get("/login/two-factor")

            self._assert_started_over(offer, test_client)
            self.assertFalse(
                self.Challenge.search([("user_id", "=", self.test_user.id)])
            )
            activation = test_client.post("/login/two-factor", json={"code": "123456"})
            self.assertEqual(self._type(activation), START_OVER)
            self.assertEqual(self._type(self._post_login(test_client)), PASSWORD_STEP)
        self.assertFalse(self.test_user.sudo().totp_enabled)

    # Remembered devices.

    def test_a_device_is_not_remembered_on_the_steps(self):
        secret = self._enable_totp()
        self._mark(pms_api_renew_password=True)
        Device = self.env["auth_totp.device"].sudo()
        with self._create_test_client() as test_client:
            self._post_login(test_client)
            verified = test_client.post(
                "/login/mfa", json={"code": _code(secret), "remember": True}
            )

            self.assertEqual(self._type(verified), PASSWORD_STEP)
            self.assertNotIn(DEVICE_COOKIE, verified.cookies)
            self.assertFalse(Device.search([("user_id", "=", self.test_user.id)]))

    # Sessions opened before the marking.

    def test_a_marked_account_loses_its_open_app_session(self):
        with self._create_test_client() as test_client:
            self._login(test_client)
            self.assertEqual(
                test_client.get("/agencies").status_code, status.HTTP_200_OK
            )

            self._mark(pms_api_require_two_factor=True)

            # The test client stops at the exception; outside tests the Odoo
            # dispatcher turns it into a 401.
            with self.assertRaises(UnauthorizedInvalidToken):
                test_client.get("/agencies")

    def _back_office_session(self, user, sid):
        session = SimpleNamespace(uid=user.id, sid=sid, session_token=None)
        session.session_token = security.compute_session_token(session, self.env)
        self.assertTrue(security.check_session(session, self.env))
        return session

    def test_a_marked_account_loses_its_open_back_office_session(self):
        session = self._back_office_session(self.test_user, "marked-session")
        other = self._back_office_session(self.env.ref("base.user_admin"), "other")

        self._mark(pms_api_renew_password=True)

        self.assertFalse(security.check_session(session, self.env))
        self.assertTrue(security.check_session(other, self.env))
        # Nor can a new one be opened while the steps are pending.
        self.assertFalse(
            self.test_user._compute_session_token("new-session"),
        )

    def test_a_strong_password_requirement_keeps_the_open_sessions(self):
        # A weak password is only told at login: until then nothing is pending.
        session = self._back_office_session(self.test_user, "strong-session")

        self._mark(pms_api_strong_password=True)

        self.assertTrue(security.check_session(session, self.env))

    # Hot patch: the code runs before the module update creates the table.

    def test_without_the_table_of_the_steps_nothing_else_breaks(self):
        self.env.flush_all()
        cr = self.env.cr
        cr.execute(
            "ALTER TABLE pms_fastapi_access_challenge "
            "RENAME TO pms_fastapi_access_challenge_away"
        )
        try:
            with self._create_test_client() as test_client:
                self._login(test_client)
                self.assertEqual(
                    test_client.post("/logout").status_code,
                    status.HTTP_204_NO_CONTENT,
                )
            # A cookie of the steps that arrives before the table exists.
            with self._create_test_client() as test_client:
                test_client.cookies.set(STEPS_COOKIE, "issued-elsewhere")
                response = test_client.post(
                    "/login/password", json={"newPassword": NEW_PASSWORD}
                )
                self.assertEqual(self._type(response), START_OVER)
                test_client.cookies.set(STEPS_COOKIE, "issued-elsewhere")
                self.assertEqual(
                    test_client.post("/logout").status_code,
                    status.HTTP_204_NO_CONTENT,
                )
            self.test_user.sudo().write({"password": STRONG_PASSWORD})
            self._enable_totp()
            self.test_user.sudo().write({"active": False})
            self.Challenge._remove_expired_challenges()
            self.env.flush_all()
        finally:
            cr.execute(
                "ALTER TABLE pms_fastapi_access_challenge_away "
                "RENAME TO pms_fastapi_access_challenge"
            )
