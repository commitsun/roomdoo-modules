# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""The password reset mail speaks the language of its user, says which user it
is for, how long the link lasts, and what to do when it was not asked for.
"""
from odoo.tests import tagged

from odoo.addons.pms.tests.common import TestPms

APP_URL = "https://app.example.org"


@tagged("post_install", "-at_install")
class TestResetPasswordMail(TestPms):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.template = cls.env.ref("pms_api_rest.pms_reset_password_email")
        cls.env["res.lang"]._activate_lang("en_US")
        cls.user = (
            cls.env["res.users"]
            .with_context(no_reset_password=True)
            .create(
                {
                    "name": "Ana García",
                    "login": "ana.garcia",
                    "email": "ana@example.org",
                    "company_id": cls.company1.id,
                    "company_ids": [(6, 0, [cls.company1.id])],
                    # The texts checked are the English ones, unless a test
                    # says otherwise.
                    "lang": "en_US",
                }
            )
        )
        cls.user.partner_id.signup_prepare(signup_type="reset")

    def _render(self, field, minutes=None):
        template = self.template.with_context(
            app_url=APP_URL, reset_password_minutes=minutes
        )
        return template._render_field(field, self.user.ids, compute_lang=True)[
            self.user.id
        ]

    def _spanish(self):
        self.env["res.lang"]._activate_lang("es_ES")
        self.env.ref("base.module_pms_api_rest")._update_translations("es_ES")
        self.user.lang = "es_ES"

    def test_written_in_the_language_of_the_user(self):
        self.assertEqual(self.template.lang, "{{ object.lang }}")
        self._spanish()
        self.assertEqual(
            self.template._render_lang(self.user.ids), {self.user.id: "es_ES"}
        )
        self.assertEqual(self._render("subject"), "Restablece tu contraseña de Roomdoo")
        body = self._render("body_html", minutes=60)
        self.assertIn("Restablecer contraseña", body)
        self.assertIn("caduca en 60 minutos", body)
        self.assertIn("ignora este correo", body)
        self.assertIn("No compartas este enlace", body)

    def test_says_which_user_and_where_the_link_leads(self):
        body = self._render("body_html", minutes=60)
        self.assertIn("<strong>ana.garcia</strong>", body)
        self.assertIn(
            f"{APP_URL}/reset-password?token={self.user.partner_id.signup_token}",
            body,
        )
        self.assertNotIn("Odoo", body)
        self.assertNotIn("Odoo", self._render("subject"))

    def test_tells_how_long_the_link_lasts(self):
        self.assertIn("expires in 42 minutes", self._render("body_html", minutes=42))
        # Without the time left (a sender that does not pass it) it does not
        # make one up.
        body = self._render("body_html")
        self.assertIn("The link expires soon", body)
        self.assertNotIn("minutes", body)
