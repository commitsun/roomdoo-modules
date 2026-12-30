import requests

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import FakeResponse, InvoicexpressBridgeCase

URL = (
    "HTTPSConnectionPool(host='test-account.app.invoicexpress.com', port=443): "
    "Max retries exceeded with url: /invoices.json?api_key=SECRETKEY "
)


@tagged("post_install", "-at_install")
class TestInvoicexpressGuards(InvoicexpressBridgeCase):
    def _surf_invoice(self, *extra_lines, journal=None):
        lines = [(self.product_surf, 1, 45.0)] + list(extra_lines)
        return self._invoice(lines, journal=journal)

    def _remove_key(self):
        self.company.invoicexpress_api_key = False
        # use_invoicexpress (journal) does not depend on the company fields.
        self.env.invalidate_all()

    # -- lines InvoiceXpress does not accept ------------------------------------

    def test_negative_lines_blocked_before_any_call(self):
        cases = {
            "negative price": (self.product_surf, 1, -5.0),
            "negative quantity": (self.product_surf, -1, 5.0),
            "discount over 100": (self.product_meal, 1, 12.0, 120.0),
            "negative discount": (self.product_meal, 1, 12.0, -10.0),
        }
        for case, line in cases.items():
            with self.subTest(case=case):
                invoice = self._surf_invoice(line)
                with self.assertRaisesRegex(
                    UserError, "does not accept lines with a negative price"
                ) as caught:
                    invoice.action_post()
                self.assertIn(invoice.invoice_line_ids[1].name, str(caught.exception))
                self.assertEqual(invoice.state, "draft")
                self.assertEqual(self.fake.calls, [])

    def test_negative_lines_allowed_without_key(self):
        self._remove_key()
        invoice = self._surf_invoice((self.product_surf, 1, -5.0))
        invoice.action_post()
        self.assertEqual(invoice.state, "posted")
        self.assertEqual(self.fake.calls, [])

    def test_negative_lines_allowed_in_journal_without_invoicexpress(self):
        journal = self.journal_ft.copy({"invoicexpress_doc_type": "none"})
        invoice = self._surf_invoice((self.product_surf, 1, -5.0), journal=journal)
        invoice.action_post()
        self.assertEqual(invoice.state, "posted")
        self.assertEqual(self.fake.calls, [])

    # -- without a key nothing changes ------------------------------------------

    def test_without_key_nothing_changes(self):
        self._remove_key()
        self.assertFalse(self.company.has_invoicexpress)
        invoice = self._surf_invoice()
        invoice.action_post()
        self.assertEqual(invoice.state, "posted")
        self.assertFalse(invoice.invoicexpress_id)
        self.assertTrue(invoice.name.startswith("TXFT/"))
        refund = invoice._reverse_moves(cancel=True)
        self.assertEqual(refund.state, "posted")
        paid = self._surf_invoice()
        paid.action_post()
        self._pay(paid)
        self.env.cr.flush()
        self.assertIn(paid.payment_state, ("paid", "in_payment"))
        draft = self._surf_invoice()
        draft.action_post()
        draft.button_draft()
        self.assertEqual(draft.state, "draft")
        self.assertEqual(self.fake.calls, [])
        self.assertFalse(self._registry_rows())

    # -- errors of the connection and of InvoiceXpress --------------------------

    def test_connection_errors_are_user_errors(self):
        cases = [
            (requests.exceptions.ConnectTimeout(URL), "did not answer in time"),
            (requests.exceptions.ReadTimeout("Read timed out."), "did not answer"),
            (requests.exceptions.ConnectionError(URL), "Could not connect"),
            (
                FakeResponse(502, text="<html><h1>502 Bad Gateway</h1></html>"),
                r"not available right now \(HTTP 502\)",
            ),
            (FakeResponse(503, text=""), r"not available right now \(HTTP 503\)"),
            (FakeResponse(429, text=""), "too many requests"),
            (
                FakeResponse(422, {"errors": [{"error": "Client is invalid"}]}),
                r"rejected the request \(HTTP 422 .*\n.*Client is invalid",
            ),
            (FakeResponse(201, text="{not json"), "could not be read"),
        ]
        for error, message in cases:
            with self.subTest(message=message):
                self.fake.clear_calls()
                invoice = self._surf_invoice()
                self.fake.fail("POST", r"^invoices\.json$", error)
                with self.assertRaisesRegex(UserError, message) as caught:
                    invoice.action_post()
                exception = caught.exception
                self.assertNotIn("SECRETKEY", str(exception))
                self.assertNotIn("<html>", str(exception))
                # Nothing of the original error reaches the traceback.
                self.assertIsNone(exception.__cause__)
                if exception.__context__ is not None:
                    self.assertTrue(exception.__suppress_context__)
                self.assertEqual(invoice.state, "draft")
                self.assertFalse(self._registry_rows())

    def test_api_key_masked_in_connection_error(self):
        invoice = self._surf_invoice()
        self.fake.fail(
            "POST", r"^invoices\.json$", requests.exceptions.ConnectionError(URL)
        )
        with self.assertLogs(
            "odoo.addons.pms_l10n_pt_account_invoicexpress", "WARNING"
        ) as logs:
            with self.assertRaisesRegex(UserError, r"api_key=\*\*\*"):
                invoice.action_post()
        self.assertNotIn("SECRETKEY", "\n".join(logs.output))

    def test_errors_while_resuming_are_user_errors(self):
        invoice = self._surf_invoice()
        self.fake.fail("PUT", r"change-state", requests.exceptions.Timeout())
        with self.assertRaisesRegex(UserError, "did not answer in time"):
            invoice.action_post()
        self.fake.fail("GET", r"^invoices/\d+\.json$", FakeResponse(502, text=""))
        with self.assertRaisesRegex(UserError, r"not available right now"):
            invoice.action_post()
        invoice.action_post()
        self.assertEqual(len(self.fake.doc_calls(kind="create")), 1)
        self.assertEqual(invoice.name, "FT S/1")

    # -- certified invoices stay as they are ------------------------------------

    def test_reset_to_draft_blocked_once_certified(self):
        """The legacy update_invoice resets posted invoices to draft first."""
        invoice = self._surf_invoice()
        invoice.action_post()
        self.assertFalse(invoice.show_reset_to_draft_button)
        with self.assertRaisesRegex(UserError, "cannot be reset to draft"):
            invoice.button_draft()
        self.assertEqual(invoice.state, "posted")
        self.assertEqual(invoice.name, "FT S/1")

    # -- the API key --------------------------------------------------------------

    def test_reception_user_certifies_without_reading_the_key(self):
        main_property = self.env.ref("pms.main_pms_property")
        user = self.env["res.users"].create(
            {
                "name": "Reception IX test",
                "login": "reception_ix_test",
                "company_id": self.company.id,
                "company_ids": [Command.set(self.company.ids)],
                "pms_property_ids": [Command.set(main_property.ids)],
                "pms_property_id": main_property.id,
                "groups_id": [
                    Command.set(
                        [
                            self.env.ref("base.group_user").id,
                            self.env.ref("account.group_account_invoice").id,
                            self.env.ref("pms.group_pms_user").id,
                        ]
                    )
                ],
            }
        )
        self.assertFalse(user.has_group("base.group_system"))
        # Without an email address the user cannot post in the chatter: the
        # message of the certification is posted by the system user.
        self.assertFalse(user.email)
        invoice = self._surf_invoice()
        invoice.with_user(user).action_post()
        self.assertEqual(invoice.name, "FT S/1")
        bodies = "\n".join(invoice.message_ids.mapped("body"))
        self.assertIn("InvoiceXpress record has been created", bodies)
        (row,) = self._registry_rows()
        self.assertEqual(row["state"], "finalized")

        company = self.company.with_user(user)
        self.assertTrue(company.has_invoicexpress)
        for field_name in ("invoicexpress_api_key", "invoicexpress_account_name"):
            with self.subTest(field=field_name):
                with self.assertRaises(AccessError):
                    company.read([field_name])
                self.assertNotIn(field_name, company.fields_get())
        admin = self.env.ref("base.user_admin")
        self.assertEqual(
            self.company.with_user(admin).invoicexpress_api_key, "SECRETKEY"
        )

    # -- email --------------------------------------------------------------------

    def test_email_failure_keeps_the_certification(self):
        self.company.invoicexpress_template_id = self.env.ref(
            "l10n_pt_account_invoicexpress.email_template_invoice"
        )
        self.partner_pt.email = "customer@example.com"
        self.fake.fail(
            "PUT", r"email-document\.json$", requests.exceptions.ConnectionError(URL)
        )
        invoice = self._surf_invoice()
        invoice.action_post()
        self.assertEqual(invoice.state, "posted")
        self.assertEqual(invoice.name, "FT S/1")
        self.assertEqual(len(self.fake.doc_calls(kind="create")), 1)
        bodies = "\n".join(invoice.message_ids.mapped("body"))
        self.assertIn("could not email it", bodies)
        self.assertNotIn("SECRETKEY", bodies)

    def test_email_sent_after_certification(self):
        self.company.invoicexpress_template_id = self.env.ref(
            "l10n_pt_account_invoicexpress.email_template_invoice"
        )
        self.partner_pt.email = "customer@example.com"
        invoice = self._surf_invoice()
        invoice.action_post()
        paths = [path for _verb, path, _payload in self.fake.calls]
        self.assertEqual(
            paths[-1], f"invoices/{invoice.invoicexpress_id}/email-document.json"
        )
