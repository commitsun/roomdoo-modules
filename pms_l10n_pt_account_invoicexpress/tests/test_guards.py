import requests

from odoo.exceptions import AccessError, UserError
from odoo.modules.neutralize import get_neutralization_queries
from odoo.tests import tagged
from odoo.tools import mute_logger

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
                # The attempt was registered before sending it, and given up.
                row = self._registry_rows()[-1]
                self.assertEqual(
                    (row["move_id"], row["state"]), (invoice.id, "discarded")
                )
                self.assertFalse(row["invoicexpress_id"])
                self.assertNotIn("SECRETKEY", row["note"])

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

    # -- the InvoiceXpress account ---------------------------------------------

    def test_documents_stay_in_their_account(self):
        """Certified with the test account, then the company moves to the real
        one: nothing is asked to the real account about that document."""
        self.company.invoicexpress_template_id = self.env.ref(
            "l10n_pt_account_invoicexpress.email_template_invoice"
        )
        self.partner_pt.email = "customer@example.com"
        invoice = self._surf_invoice()
        invoice.action_post()
        self.assertEqual(invoice.invoicexpress_account, "test-account")
        self.company.invoicexpress_account_name = "Real-Account"
        self.env.invalidate_all()
        self.fake.clear_calls()
        Report = self.env["ir.actions.report"].with_context(force_report_rendering=True)
        cases = {
            "pdf": lambda: Report._render_qweb_pdf(
                "account.account_invoices", invoice.ids
            ),
            "email": lambda: invoice.action_send_invoicexpress_email(
                ignore_no_config=True
            ),
            "credit note": lambda: invoice._reverse_moves(cancel=True),
        }
        for case, action in cases.items():
            with self.subTest(case=case):
                with self.assertRaisesRegex(
                    UserError,
                    "certified in the InvoiceXpress account test-account, and the "
                    "company now uses real-account",
                ):
                    action()
                self.assertEqual(self.fake.calls, [])

    def test_document_of_another_account_is_not_issued_again(self):
        """The answer of the certification was lost in the old account: it may
        be certified there, so the new account does not issue another one."""
        for lost in ("creation", "certification"):
            with self.subTest(lost=lost):
                self.company.invoicexpress_account_name = "test-account"
                self.env.invalidate_all()
                invoice = self._surf_invoice()
                self.fake.fail(
                    "PUT",
                    r"change-state",
                    requests.exceptions.Timeout(),
                    apply_first=lost == "certification",
                )
                with self.assertRaises(UserError):
                    invoice.action_post()
                self.company.invoicexpress_account_name = "real-account"
                self.env.invalidate_all()
                self.fake.clear_calls()
                with self.assertRaisesRegex(
                    UserError, "has a document in the InvoiceXpress account test-acc"
                ):
                    invoice.action_post()
                self.assertFalse(self.fake.doc_calls())

    # -- the button of l10n_pt_account_invoicexpress ---------------------------

    def test_create_document_only_for_validated_invoices(self):
        """The method is public: a draft is never certified, and an invoice
        validated before the key was set is certified by an administrator only,
        through the whole flow (document type, email)."""
        draft = self._surf_invoice()
        with self.assertRaisesRegex(UserError, "only validated invoices"):
            draft.action_create_invoicexpress_invoice()
        self.assertFalse(self.fake.doc_calls())
        self.assertFalse(draft.invoicexpress_id)

        self._remove_key()
        posted = self._surf_invoice()
        posted.action_post()
        self._pay(posted)
        self.company.invoicexpress_api_key = "SECRETKEY"
        self.env.invalidate_all()
        user = self._reception_user()
        with self.assertRaisesRegex(UserError, "Only administrators"):
            posted.with_user(user).action_create_invoicexpress_invoice()
        self.assertFalse(self.fake.doc_calls())
        posted.action_create_invoicexpress_invoice()
        self.assertEqual(self.fake.created_paths(), ["invoice_receipts.json"])
        self.assertEqual(posted.name, "FR S/1")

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
        user = self._reception_user()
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

    def test_credentials_cannot_be_guessed_by_searching_or_grouping(self):
        """Groups only protect reading: searching, grouping or aggregating by
        a stored field would give the key away, one character at a time."""
        Company = self.env["res.company"].with_user(self._reception_user())
        domain = [("id", "=", self.company.id)]
        for field_name, value in (
            ("invoicexpress_api_key", "SECRETKEY"),
            ("invoicexpress_account_name", "test-account"),
        ):
            with self.subTest(field=field_name):
                with self.assertRaises(UserError):
                    Company.read_group(domain, [field_name], [field_name])
                with self.assertRaises(UserError):
                    Company.read_group(domain, [f"{field_name}:max"], ["country_id"])
                with mute_logger("odoo.osv.expression"):
                    right = Company.search_read(
                        domain + [(field_name, "=like", value[:3] + "%")], ["id"]
                    )
                    wrong = Company.search_read(
                        domain + [(field_name, "=like", "X%")], ["id"]
                    )
                    counts = [
                        Company.search_count(domain + [(field_name, "=", guess)])
                        for guess in (value, "not-the-value")
                    ]
                self.assertEqual(right, wrong)
                self.assertEqual(counts[0], counts[1])

    def test_settings_set_and_empty_the_credentials(self):
        """Administrators still set them in the settings, kept in the columns
        of l10n_pt_account_invoicexpress (where its fields read them)."""
        Settings = self.env["res.config.settings"].with_user(
            self.env.ref("base.user_admin")
        )
        Settings.create(
            {
                "invoicexpress_account_name": "other-account",
                "invoicexpress_api_key": "OTHERKEY",
            }
        ).execute()
        self.env.invalidate_all()
        self.env.cr.execute(
            "SELECT invoicexpress_account_name, invoicexpress_api_key"
            "  FROM res_company WHERE id = %s",
            (self.company.id,),
        )
        self.assertEqual(self.env.cr.fetchone(), ("other-account", "OTHERKEY"))
        self.assertEqual(self.company.invoicexpress_api_key, "OTHERKEY")
        self.assertTrue(self.company.has_invoicexpress)
        Settings.create({"invoicexpress_api_key": False}).execute()
        self.env.invalidate_all()
        self.assertFalse(self.company.has_invoicexpress)
        self.assertEqual(self.company.invoicexpress_account_name, "other-account")
        invoice = self._surf_invoice()
        invoice.action_post()
        self.assertFalse(invoice.invoicexpress_id)
        self.assertEqual(self.fake.calls, [])

    def test_neutralized_copy_never_calls_invoicexpress(self):
        """A copy of the database neutralized for testing (odoo-bin
        neutralize) keeps no credentials: it never certifies anything."""
        queries = list(
            get_neutralization_queries(["pms_l10n_pt_account_invoicexpress"])
        )
        self.assertTrue(queries, "The module must bring data/neutralize.sql.")
        for query in queries:
            self.env.cr.execute(query)
        self.env.invalidate_all()
        self.assertFalse(self.company.has_invoicexpress)
        self.assertFalse(self.company.invoicexpress_account_name)
        invoice = self._surf_invoice()
        invoice.action_post()
        self.assertEqual(invoice.state, "posted")
        self.assertFalse(invoice.invoicexpress_id)
        self.assertEqual(self.fake.calls, [])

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
