from datetime import timedelta

from fastapi import status

from odoo import fields

from odoo.addons.pms_api_rest.models.res_users import ACCESS_STEP_FIELDS
from odoo.addons.pms_fastapi.tests.common import CommonTestPmsApi

from ..models.res_users import REFRESH_TOKEN_REUSE_INTERVAL, refresh_token_digest


class TestRefreshToken(CommonTestPmsApi):
    def _refresh(self, test_client, token):
        # The cookie is scoped to the real route path, which the test client
        # does not use, so it is handed over explicitly.
        return test_client.post(
            "/refresh-token", headers={"Cookie": f"refresh={token}"}
        )

    def _token_record(self, token):
        return self.env["fastapi.user.refresh.token"].search(
            [("token", "=", refresh_token_digest(token))]
        )

    def _login_token(self, test_client):
        # The table only keeps a digest: the token itself is in the cookie.
        return self._login(test_client).cookies.get("refresh")

    def _validator(self):
        return self.env["auth.jwt.validator"].sudo()._get_validator_by_name("api_pms")

    def test_a_token_just_exchanged_still_renews_the_session(self):
        with self._create_test_client() as test_client:
            token = self._login_token(test_client)

            first = self._refresh(test_client, token)
            second = self._refresh(test_client, token)

            self.assertEqual(first.status_code, status.HTTP_204_NO_CONTENT, first.text)
            self.assertEqual(
                second.status_code, status.HTTP_204_NO_CONTENT, second.text
            )

    def test_an_exchanged_token_only_lives_on_for_the_reuse_interval(self):
        with self._create_test_client() as test_client:
            token = self._login_token(test_client)

            self._refresh(test_client, token)

            limit = fields.Datetime.now() + timedelta(
                seconds=REFRESH_TOKEN_REUSE_INTERVAL
            )
            self.assertLessEqual(self._token_record(token).expire, limit)

    def test_presenting_it_again_does_not_stretch_its_life(self):
        with self._create_test_client() as test_client:
            token = self._login_token(test_client)
            self._refresh(test_client, token)
            record = self._token_record(token)
            record.expire = fields.Datetime.now() + timedelta(seconds=5)
            expire = record.expire

            self._refresh(test_client, token)

            self.assertEqual(self._token_record(token).expire, expire)

    def test_once_the_interval_is_over_it_no_longer_renews(self):
        with self._create_test_client() as test_client:
            token = self._login_token(test_client)
            self._refresh(test_client, token)
            self._token_record(token).expire = fields.Datetime.now() - timedelta(
                seconds=1
            )

            response = self._refresh(test_client, token)

            self.assertEqual(
                response.status_code, status.HTTP_401_UNAUTHORIZED, response.text
            )

    def test_the_table_keeps_a_digest_not_the_token(self):
        with self._create_test_client() as test_client:
            token = self._login_token(test_client)

            stored = self.test_user.fastapi_refresh_token_ids.mapped("token")

            self.assertTrue(token)
            self.assertEqual(stored, [refresh_token_digest(token)])
            self.assertNotIn(token, stored)

    def test_a_new_password_ends_the_sessions(self):
        with self._create_test_client() as test_client:
            token = self._login_token(test_client)

            self.test_user.password = "another-supersecret"

            self.assertFalse(self._token_record(token))
            response = self._refresh(test_client, token)
            self.assertEqual(
                response.status_code, status.HTTP_401_UNAUTHORIZED, response.text
            )

    def test_requiring_a_step_at_the_next_login_ends_the_sessions(self):
        for flag in ACCESS_STEP_FIELDS:
            with self.subTest(flag=flag), self._create_test_client() as test_client:
                self.test_user.sudo().write(dict.fromkeys(ACCESS_STEP_FIELDS, False))
                token = self._login_token(test_client)

                self.test_user.sudo().write({flag: True})

                self.assertFalse(self._token_record(token))
                response = self._refresh(test_client, token)
                self.assertEqual(
                    response.status_code, status.HTTP_401_UNAUTHORIZED, response.text
                )

    def test_archiving_the_user_ends_the_sessions(self):
        with self._create_test_client() as test_client:
            token = self._login_token(test_client)

            self.test_user.active = False

            self.assertFalse(self._token_record(token))
            response = self._refresh(test_client, token)
            self.assertEqual(
                response.status_code, status.HTTP_401_UNAUTHORIZED, response.text
            )

    def test_an_archived_user_cannot_renew_a_token_left_behind(self):
        with self._create_test_client() as test_client:
            token = self._login_token(test_client)
            # Archived behind the ORM's back, so the token row survives.
            self.env.cr.execute(
                "UPDATE res_users SET active = false WHERE id = %s",
                (self.test_user.id,),
            )
            self.test_user.invalidate_recordset(["active"])

            response = self._refresh(test_client, token)

            self.assertTrue(self._token_record(token))
            self.assertEqual(
                response.status_code, status.HTTP_401_UNAUTHORIZED, response.text
            )

    def test_rotating_the_refresh_secret_ends_the_sessions(self):
        with self._create_test_client() as test_client:
            token = self._login_token(test_client)
            validator = self._validator()

            validator.refresh_token_secret = "rotated-" + (
                validator.refresh_token_secret or ""
            )

            response = self._refresh(test_client, token)
            self.assertEqual(
                response.status_code, status.HTTP_401_UNAUTHORIZED, response.text
            )

    def test_a_token_that_is_not_signed_is_refused(self):
        with self._create_test_client() as test_client:
            self._login(test_client)
            forged = "not-a-signed-token"
            self.test_user._add_refresh_token(forged, 3600)

            response = self._refresh(test_client, forged)

            self.assertEqual(
                response.status_code, status.HTTP_401_UNAUTHORIZED, response.text
            )
