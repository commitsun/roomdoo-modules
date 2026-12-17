import base64
import time

from fastapi import status

from odoo.addons.auth_totp.models.totp import hotp
from odoo.addons.pms_fastapi.tests.common import CommonTestPmsApi


class CommonTestAuth(CommonTestPmsApi):
    def _enable_two_factor(self, test_client, password="supersecret"):
        """Through the API, the way the client does it."""
        offer = test_client.get("/user/two-factor").json()
        code = hotp(base64.b32decode(offer["secret"]), int(time.time() / 30))
        response = test_client.post(
            "/user/two-factor", json={"code": str(code), "password": password}
        )
        self.assertEqual(
            response.status_code, status.HTTP_204_NO_CONTENT, response.text
        )
        self.assertTrue(self.test_user.sudo().totp_enabled)

    def _change_password(self, test_client, old_password, new_password):
        return test_client.patch(
            "/user/change-password",
            json={"oldPassword": old_password, "newPassword": new_password},
        )

    def _assert_password(self, password, valid=True):
        with self._create_test_client() as test_client:
            response = test_client.post(
                "/login", json={"username": "test_pms_api", "password": password}
            )
        # With a second factor, a right password is answered with the demand
        # for the code instead of with a session.
        error = "/errors/mfa-required" if valid else "/errors/invalid-credentials"
        self.assertEqual(response.json()["type"], error, response.text)

    def test_password_change_with_two_factor(self):
        with self._create_test_client() as test_client:
            self._login(test_client)
            self._enable_two_factor(test_client)

            response = self._change_password(test_client, "supersecret", "supersecret1")

            self.assertEqual(
                response.status_code, status.HTTP_204_NO_CONTENT, response.text
            )
        self._assert_password("supersecret1")
        self._assert_password("supersecret", valid=False)

    def test_password_change_with_two_factor_and_wrong_password(self):
        with self._create_test_client() as test_client:
            self._login(test_client)
            self._enable_two_factor(test_client)

            response = self._change_password(test_client, "nope", "supersecret1")

            self.assertEqual(
                response.status_code, status.HTTP_401_UNAUTHORIZED, response.text
            )
        self._assert_password("supersecret")
        self._assert_password("supersecret1", valid=False)

    def test_password_change_with_wrong_password(self):
        with self._create_test_client() as test_client:
            self._login(test_client)

            response = self._change_password(test_client, "nope", "supersecret1")

            self.assertEqual(
                response.status_code, status.HTTP_401_UNAUTHORIZED, response.text
            )
            self._login(test_client)

    def test_password_change(self):
        with self._create_test_client() as test_client:
            response = self._login(test_client)
            payload = {"oldPassword": "supersecret", "newPassword": "supersecret1"}
            response = test_client.patch("/user/change-password", json=payload)
            self.assertEqual(
                response.status_code, status.HTTP_204_NO_CONTENT, response.text
            )
            response = test_client.patch("/user/change-password", json=payload)
            self.assertEqual(
                response.status_code, status.HTTP_401_UNAUTHORIZED, response.text
            )

    def test_reset_password_mail(self):
        with self._create_test_client() as test_client:
            self.test_user.signup_token = None
            self.test_user.password = "a_different_password"
            payload = {"email": self.test_user.email}
            response = test_client.post("/send-mail-reset-password", json=payload)
            self.assertEqual(
                response.status_code, status.HTTP_204_NO_CONTENT, response.text
            )
            reset_password_payload = {
                "resetToken": self.test_user.signup_token,
                "newPassword": "supersecret",
            }
            response = test_client.patch("/reset-password", json=reset_password_payload)
            self.assertEqual(
                response.status_code, status.HTTP_204_NO_CONTENT, response.text
            )
            response = self._login(test_client)

            payload = {"email": "not_exists@example.org"}
            self.assertEqual(
                response.status_code, status.HTTP_204_NO_CONTENT, response.text
            )

    def test_get_availability_rule_fields(self):
        with self._create_test_client() as test_client:
            response = self._login(test_client)
            response = test_client.get("/user/availability-rule-fields")
            self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
