"""The page of the back office that sends a user with pending steps to the app
is read by someone whose login never finished."""
from odoo import http
from odoo.tests import HttpCase, tagged

from odoo.addons.pms_fastapi.models.res_users import REQUIRED_STEPS_URL


@tagged("post_install", "-at_install")
class TestRequiredStepsPage(HttpCase):
    def setUp(self):
        super().setUp()
        # Either language may be inactive in a fresh database
        self.env["res.lang"]._activate_lang("es_ES")
        self.env["res.lang"]._activate_lang("en_US")

    def _marked_user(self, lang):
        return self.env["res.users"].create(
            {
                "name": f"Marked {lang}",
                "login": f"marked.{lang.lower()}@example.org",
                "password": "supersecret",
                "lang": lang,
                "pms_api_renew_password": True,
            }
        )

    def _open_page_halfway_through_the_login_of(self, user):
        # Where /web/login leaves a user who owes the steps: a session that
        # says who logged in, without a user yet.
        self.authenticate(None, None)
        self.session["pre_uid"] = user.id
        self.session["pre_login"] = user.login
        http.root.session_store.save(self.session)
        response = self.url_open(REQUIRED_STEPS_URL)
        self.assertEqual(response.status_code, 200)
        return response.text

    def test_the_page_speaks_the_language_of_the_user(self):
        text = self._open_page_halfway_through_the_login_of(self._marked_user("es_ES"))

        self.assertIn("Esta cuenta tiene pasos pendientes", text)

    def test_the_page_stays_in_english_for_an_english_speaker(self):
        text = self._open_page_halfway_through_the_login_of(self._marked_user("en_US"))

        self.assertIn("This account has pending steps", text)
