import base64
import os
import time

from fastapi import status

from odoo.exceptions import AccessDenied

from odoo.addons.auth_totp.models.totp import hotp
from odoo.addons.pms_fastapi.tests.common import CommonTestPmsApi

LOGIN = "test_pms_api"
WEAK_PASSWORD = "supersecret"
STRONG_PASSWORD = "Clave-Segura-2026"
NEW_PASSWORD = "Otra-Clave-Nueva-77"

PASSWORD_STEP = "/errors/password-change-required"
TWO_FACTOR_STEP = "/errors/mfa-enrollment-required"


def _code(secret):
    return str(hotp(base64.b32decode(secret), int(time.time() / 30))).zfill(6)


def _wrong_code(secret):
    return str((int(_code(secret)) + 500000) % 1000000).zfill(6)


class TestLoginRequiredSteps(CommonTestPmsApi):
    def _post_login(self, test_client, password=WEAK_PASSWORD):
        return test_client.post(
            "/login", json={"username": LOGIN, "password": password}
        )

    def _mark(self, **flags):
        self.test_user.sudo().write(flags)

    def _steps(self, response):
        self.assertEqual(
            response.status_code, status.HTTP_401_UNAUTHORIZED, response.text
        )
        body = response.json()
        return body["type"], body["pendingSteps"]

    def _assert_session(self, response, test_client):
        self.assertEqual(
            response.status_code, status.HTTP_204_NO_CONTENT, response.text
        )
        self.assertEqual(test_client.get("/agencies").status_code, status.HTTP_200_OK)

    def _enable_totp(self):
        secret = base64.b32encode(os.urandom(20)).decode()
        self.test_user.sudo().totp_secret = secret
        return secret

    def test_an_unmarked_account_logs_in_as_before(self):
        with self._create_test_client() as test_client:
            response = self._post_login(test_client)

            self._assert_session(response, test_client)

    def test_a_renewal_is_asked_before_the_session(self):
        self._mark(pms_api_renew_password=True)
        with self._create_test_client() as test_client:
            response = self._post_login(test_client)

            self.assertEqual(self._steps(response), (PASSWORD_STEP, [PASSWORD_STEP]))
            self.assertEqual(
                test_client.get("/agencies").status_code,
                status.HTTP_401_UNAUTHORIZED,
            )

            renewed = test_client.post(
                "/login/password", json={"newPassword": NEW_PASSWORD}
            )

            self._assert_session(renewed, test_client)
        self.assertFalse(self.test_user.sudo().pms_api_renew_password)
        self.test_user.with_user(self.test_user)._check_credentials(
            NEW_PASSWORD, {"interactive": True}
        )

    def test_a_password_against_the_policy_is_refused(self):
        self._mark(pms_api_renew_password=True)
        with self._create_test_client() as test_client:
            self._post_login(test_client)

            response = test_client.post(
                "/login/password", json={"newPassword": "short"}
            )

            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            body = response.json()
            self.assertEqual(body["type"], "/errors/password-too-weak")
            self.assertIn("minLength", body["unmetRules"])

    def test_a_password_with_the_login_in_it_is_refused(self):
        self._mark(pms_api_renew_password=True)
        with self._create_test_client() as test_client:
            self._post_login(test_client)

            response = test_client.post(
                "/login/password", json={"newPassword": f"X-{LOGIN}-2026"}
            )

            self.assertEqual(response.json()["unmetRules"], ["noUsername"])

    def test_the_current_password_is_not_a_renewal(self):
        self.test_user.sudo().password = STRONG_PASSWORD
        self._mark(pms_api_renew_password=True)
        with self._create_test_client() as test_client:
            self._post_login(test_client, STRONG_PASSWORD)

            response = test_client.post(
                "/login/password", json={"newPassword": STRONG_PASSWORD}
            )

            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertEqual(response.json()["type"], "/errors/password-reused")

    def test_a_two_factor_setup_is_asked_before_the_session(self):
        self._mark(pms_api_require_two_factor=True)
        with self._create_test_client() as test_client:
            response = self._post_login(test_client)
            self.assertEqual(
                self._steps(response), (TWO_FACTOR_STEP, [TWO_FACTOR_STEP])
            )

            offer = test_client.get("/login/two-factor")
            self.assertEqual(offer.status_code, status.HTTP_200_OK, offer.text)
            secret = offer.json()["secret"]
            self.assertTrue(offer.json()["uri"].startswith("otpauth://totp/"))

            wrong = test_client.post(
                "/login/two-factor", json={"code": _wrong_code(secret)}
            )
            self.assertEqual(wrong.json()["type"], "/errors/mfa-invalid-code")

            enabled = test_client.post(
                "/login/two-factor", json={"code": _code(secret)}
            )

            self._assert_session(enabled, test_client)
        self.assertTrue(self.test_user.sudo().totp_enabled)
        # The requirement stays: it is met now, so the code is what is asked.
        with self._create_test_client() as test_client:
            again = self._post_login(test_client)
            self.assertEqual(again.json()["type"], "/errors/mfa-required")

    def test_both_steps_come_in_order(self):
        self._mark(pms_api_renew_password=True, pms_api_require_two_factor=True)
        with self._create_test_client() as test_client:
            response = self._post_login(test_client)
            self.assertEqual(
                self._steps(response),
                (PASSWORD_STEP, [PASSWORD_STEP, TWO_FACTOR_STEP]),
            )

            # The second factor is not offered before the password is renewed:
            # asked for out of order, the login starts over.
            early = test_client.get("/login/two-factor")
            self.assertEqual(early.status_code, status.HTTP_401_UNAUTHORIZED)
            self.assertEqual(early.json()["type"], "/errors/mfa-too-many-attempts")
            self.assertEqual(
                self._steps(self._post_login(test_client)),
                (PASSWORD_STEP, [PASSWORD_STEP, TWO_FACTOR_STEP]),
            )

            renewed = test_client.post(
                "/login/password", json={"newPassword": NEW_PASSWORD}
            )
            self.assertEqual(self._steps(renewed), (TWO_FACTOR_STEP, [TWO_FACTOR_STEP]))
            self.assertEqual(
                test_client.get("/agencies").status_code,
                status.HTTP_401_UNAUTHORIZED,
            )

            secret = test_client.get("/login/two-factor").json()["secret"]
            enabled = test_client.post(
                "/login/two-factor", json={"code": _code(secret)}
            )

            self._assert_session(enabled, test_client)

    def test_the_code_comes_before_the_steps(self):
        secret = self._enable_totp()
        self._mark(pms_api_renew_password=True)
        with self._create_test_client() as test_client:
            response = self._post_login(test_client)
            self.assertEqual(response.json()["type"], "/errors/mfa-required")

            verified = test_client.post(
                "/login/mfa", json={"code": _code(secret), "remember": False}
            )
            self.assertEqual(self._steps(verified), (PASSWORD_STEP, [PASSWORD_STEP]))

            renewed = test_client.post(
                "/login/password", json={"newPassword": NEW_PASSWORD}
            )

            self._assert_session(renewed, test_client)

    def test_a_remembered_device_does_not_skip_the_steps(self):
        secret = self._enable_totp()
        with self._create_test_client() as test_client:
            self._post_login(test_client)
            test_client.post(
                "/login/mfa", json={"code": _code(secret), "remember": True}
            )
            self._mark(pms_api_renew_password=True)

            response = self._post_login(test_client)

            self.assertEqual(self._steps(response), (PASSWORD_STEP, [PASSWORD_STEP]))

    def test_a_new_password_forgets_the_remembered_devices(self):
        secret = self._enable_totp()
        with self._create_test_client() as test_client:
            self._post_login(test_client)
            test_client.post(
                "/login/mfa", json={"code": _code(secret), "remember": True}
            )
            self.test_user.sudo().password = STRONG_PASSWORD

            response = self._post_login(test_client, STRONG_PASSWORD)

            self.assertEqual(response.json()["type"], "/errors/mfa-required")

    def test_a_weak_password_is_replaced_when_a_strong_one_is_required(self):
        self._mark(pms_api_strong_password=True)
        with self._create_test_client() as test_client:
            response = self._post_login(test_client)

            self.assertEqual(self._steps(response), (PASSWORD_STEP, [PASSWORD_STEP]))

            renewed = test_client.post(
                "/login/password", json={"newPassword": NEW_PASSWORD}
            )

            self._assert_session(renewed, test_client)
        # A strong password goes straight in.
        with self._create_test_client() as test_client:
            response = self._post_login(test_client, NEW_PASSWORD)
            self._assert_session(response, test_client)

    def test_steps_without_their_login_are_refused(self):
        with self._create_test_client() as test_client:
            response = test_client.post(
                "/login/password", json={"newPassword": NEW_PASSWORD}
            )

            self.assertEqual(response.json()["type"], "/errors/mfa-too-many-attempts")

    def test_enough_wrong_codes_end_the_steps(self):
        self._mark(pms_api_require_two_factor=True)
        with self._create_test_client() as test_client:
            self._post_login(test_client)
            secret = test_client.get("/login/two-factor").json()["secret"]

            for _attempt in range(4):
                test_client.post(
                    "/login/two-factor", json={"code": _wrong_code(secret)}
                )
            last = test_client.post(
                "/login/two-factor", json={"code": _wrong_code(secret)}
            )
            self.assertEqual(last.json()["type"], "/errors/mfa-too-many-attempts")

            late = test_client.post("/login/two-factor", json={"code": _code(secret)})
            self.assertEqual(late.json()["type"], "/errors/mfa-too-many-attempts")
        self.assertFalse(self.test_user.sudo().totp_enabled)

    def test_logout_closes_the_steps(self):
        self._mark(pms_api_renew_password=True)
        with self._create_test_client() as test_client:
            self._post_login(test_client)

            test_client.post("/logout")
            response = test_client.post(
                "/login/password", json={"newPassword": NEW_PASSWORD}
            )

            self.assertEqual(response.json()["type"], "/errors/mfa-too-many-attempts")
        self.assertTrue(self.test_user.sudo().pms_api_renew_password)

    def test_the_password_policy_is_public(self):
        with self._create_test_client() as test_client:
            response = test_client.get("/password-policy")

            self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
            self.assertEqual(
                response.json(),
                {
                    "minLength": 12,
                    "rules": [
                        "minLength",
                        "letterCase",
                        "numberAndSymbol",
                        "noUsername",
                        "notCurrent",
                    ],
                },
            )

    def test_the_minimum_length_never_goes_below_odoo_policy(self):
        self.env["ir.config_parameter"].sudo().set_param(
            "auth_password_policy.minlength", 16
        )
        with self._create_test_client() as test_client:
            response = test_client.get("/password-policy")

            self.assertEqual(response.json()["minLength"], 16)

    def test_logins_without_steps_take_api_keys_only_while_marked(self):
        user = self.test_user.with_user(self.test_user)
        user._check_credentials(WEAK_PASSWORD, {"interactive": False})

        self._mark(pms_api_require_two_factor=True)

        with self.assertRaises(AccessDenied):
            user._check_credentials(WEAK_PASSWORD, {"interactive": False})

    def test_the_back_office_sends_a_marked_user_to_the_app(self):
        self.assertFalse(self.test_user._mfa_url())

        self._mark(pms_api_renew_password=True)

        self.assertEqual(self.test_user._mfa_url(), "/web/login/pms_required_steps")

    def test_an_old_session_cannot_be_renewed_while_marked(self):
        endpoint = self.env["pms.fastapi.login.endpoint"]
        self._mark(pms_api_renew_password=True)

        with self.assertRaises(AccessDenied):
            endpoint._get_login_response_with_cookies(self.test_user)
