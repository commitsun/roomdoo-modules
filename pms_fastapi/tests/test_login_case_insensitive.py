"""The login does not depend on the letter case of what is typed, unless that
leaves the user in doubt: an exact match wins, and logins that only differ in
case are never guessed between."""
from fastapi import status

from odoo.addons.pms_fastapi.tests.common import CommonTestPmsApi


class TestLoginCaseInsensitive(CommonTestPmsApi):
    def _post_login(self, test_client, username, password="supersecret"):
        return test_client.post(
            "/login", json={"username": username, "password": password}
        )

    def _assert_refused(self, response):
        self.assertEqual(
            response.status_code, status.HTTP_401_UNAUTHORIZED, response.text
        )
        self.assertEqual(response.json()["type"], "/errors/invalid-credentials")

    def test_letter_case_and_spaces_do_not_matter(self):
        with self._create_test_client() as test_client:
            response = self._post_login(test_client, " Test_PMS_Api ")
            self.assertEqual(
                response.status_code, status.HTTP_204_NO_CONTENT, response.text
            )
            # The session belongs to the real login, which is what every later
            # request is resolved by.
            response = test_client.get("/agencies")
            self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)

    def test_an_exact_match_wins(self):
        self.env["res.users"].create(
            {
                "name": "Upper",
                "login": "TEST_PMS_API",
                "password": "other-secret",
            }
        )
        with self._create_test_client() as test_client:
            # The exact login is the user with that very spelling...
            self._assert_refused(self._post_login(test_client, "TEST_PMS_API"))
            response = self._post_login(test_client, "TEST_PMS_API", "other-secret")
            self.assertEqual(
                response.status_code, status.HTTP_204_NO_CONTENT, response.text
            )
            # ...and any other spelling is in doubt between the two.
            self._assert_refused(self._post_login(test_client, "Test_Pms_Api"))

    def test_wildcards_only_match_themselves(self):
        with self._create_test_client() as test_client:
            self._assert_refused(self._post_login(test_client, "test%"))
            self._assert_refused(self._post_login(test_client, "test_pms_ap_"))
