import io
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools.pdf import PdfFileReader

from odoo.addons.base.models.ir_actions_report import IrActionsReport

from .common import FakeResponse, InvoicexpressBridgeCase, fake_pdf

REPORT = "account.account_invoices"


@tagged("post_install", "-at_install")
class TestInvoicexpressPdf(InvoicexpressBridgeCase):
    def setUp(self):
        super().setUp()
        patcher = patch.object(type(self.env["account.move"]), "_pms_ix_pdf_wait")
        self.wait = patcher.start()
        self.addCleanup(patcher.stop)
        self.Report = self.env["ir.actions.report"].with_context(
            force_report_rendering=True
        )

    def _certified(self, price=45.0):
        invoice = self._invoice([(self.product_surf, 1, price)])
        invoice.action_post()
        self.assertTrue(invoice.invoicexpress_id)
        return invoice

    def _page_widths(self, content):
        reader = PdfFileReader(io.BytesIO(content), strict=False)
        return [
            int(reader.getPage(index).mediaBox.getWidth())
            for index in range(reader.getNumPages())
        ]

    def _ix_width(self, invoice):
        return self.fake.pdf_width(int(invoice.invoicexpress_id))

    def test_pdf_of_invoicexpress_after_202(self):
        """202 while InvoiceXpress generates it, then the PDF it publishes."""
        invoice = self._certified()
        self.fake.clear_calls()
        content, kind = self.Report._render_qweb_pdf(REPORT, invoice.ids)
        self.assertEqual(kind, "pdf")
        self.assertEqual(self._page_widths(content), [self._ix_width(invoice)])
        ix_id = invoice.invoicexpress_id
        self.assertEqual(
            self.fake.pdf_calls(),
            [
                f"api/pdf/{ix_id}.json",
                f"api/pdf/{ix_id}.json",
                f"https://fake.invoicexpress.test/{ix_id}.pdf",
            ],
        )
        self.assertEqual(self.wait.call_count, 1)

    def test_pdf_kept_on_the_invoice(self):
        """Downloaded once: printing again does not call InvoiceXpress."""
        invoice = self._certified()
        self.Report._render_qweb_pdf(REPORT, invoice.ids)
        self.fake.clear_calls()
        content, _kind = self.Report._render_qweb_pdf(REPORT, invoice.ids)
        self.assertEqual(self.fake.calls, [])
        self.assertEqual(self._page_widths(content), [self._ix_width(invoice)])
        attachments = self.env["ir.attachment"].search(
            [("res_model", "=", "account.move"), ("res_id", "=", invoice.id)]
        )
        self.assertEqual(attachments.mapped("name"), ["FT S_1.pdf"])

    def test_pdf_not_found(self):
        """No PDF in InvoiceXpress: a clear error, never the PDF of Odoo."""
        invoice = self._certified()
        self.fake.fail("GET", r"^api/pdf/", FakeResponse(404))
        odoo_pdf = patch.object(IrActionsReport, "_render_qweb_pdf_prepare_streams")
        with odoo_pdf as rendered:
            with self.assertRaisesRegex(UserError, "has no PDF for FT S/1"):
                self.Report._render_qweb_pdf(REPORT, invoice.ids)
        rendered.assert_not_called()

    def test_pdf_still_being_generated(self):
        invoice = self._certified()
        self.fake.pdf_pending_polls = 99
        with self.assertRaisesRegex(UserError, "still preparing the PDF of FT S/1"):
            self.Report._render_qweb_pdf(REPORT, invoice.ids)
        self.assertEqual(len(self.fake.pdf_calls()), 5)

    def test_pdf_download_fails(self):
        invoice = self._certified()
        self.fake.fail("GET", r"\.pdf$", FakeResponse(403, text="<html>denied"))
        with self.assertRaisesRegex(UserError, "could not be downloaded"):
            self.Report._render_qweb_pdf(REPORT, invoice.ids)

    def test_mix_of_certified_and_not_certified(self):
        """Each invoice keeps its place; only the others are rendered by Odoo."""
        first = self._certified(45.0)
        journal = self.journal_ft.copy({"invoicexpress_doc_type": "none"})
        not_certified = self._invoice([(self.product_surf, 1, 30.0)], journal=journal)
        not_certified.action_post()
        self.assertFalse(not_certified.invoicexpress_id)
        last = self._certified(50.0)

        def odoo_pdf(report, report_ref, data, res_ids=None):
            # Narrower than any page of the fake InvoiceXpress.
            return {
                res_id: {"stream": io.BytesIO(fake_pdf(50)), "attachment": None}
                for res_id in res_ids
            }

        with patch.object(
            IrActionsReport,
            "_render_qweb_pdf_prepare_streams",
            autospec=True,
            side_effect=odoo_pdf,
        ) as rendered:
            content, _kind = self.Report._render_qweb_pdf(
                REPORT, [first.id, not_certified.id, last.id]
            )
        self.assertEqual(rendered.call_args.kwargs["res_ids"], [not_certified.id])
        self.assertEqual(
            self._page_widths(content),
            [self._ix_width(first), 50, self._ix_width(last)],
        )

    def test_not_certified_invoices_untouched(self):
        journal = self.journal_ft.copy({"invoicexpress_doc_type": "none"})
        invoice = self._invoice([(self.product_surf, 1, 30.0)], journal=journal)
        invoice.action_post()
        streams = {invoice.id: {"stream": io.BytesIO(fake_pdf(50)), "attachment": None}}
        with patch.object(
            IrActionsReport,
            "_render_qweb_pdf_prepare_streams",
            autospec=True,
            return_value=streams,
        ) as rendered:
            self.Report._render_qweb_pdf_prepare_streams(
                REPORT, {}, res_ids=invoice.ids
            )
        self.assertEqual(rendered.call_args.kwargs["res_ids"], invoice.ids)
        self.assertFalse(self.fake.pdf_calls())

    def _kept_pdfs(self):
        """PDFs of InvoiceXpress committed, whatever happens to the print."""
        with self.env.registry.cursor() as cr:
            cr.execute(
                """
                SELECT res_id FROM ir_attachment
                 WHERE res_model = 'account.move' AND description = %s
                """,
                ("InvoiceXpress PDF",),
            )
            return {row[0] for row in cr.fetchall()}

    def _clean_kept_pdfs(self, invoices):
        with self.env.registry.cursor() as cr:
            cr.execute(
                """
                DELETE FROM ir_attachment
                 WHERE res_model = 'account.move' AND description = %s
                   AND res_id IN %s
                """,
                ("InvoiceXpress PDF", tuple(invoices.ids)),
            )

    def _many_certified(self, count):
        invoices = self.env["account.move"]
        for index in range(count):
            invoices |= self._certified(10.0 + index)
        self.addCleanup(self._clean_kept_pdfs, invoices)
        self.fake.clear_calls()
        return invoices

    def test_many_pdfs_downloaded_a_few_at_a_time(self):
        """InvoiceXpress allows 100 requests a minute: a print of many invoices
        never printed downloads 20 of them, keeps them and says to print
        again; the next print takes them from the invoices."""
        invoices = self._many_certified(25)
        with self.assertRaisesRegex(
            UserError, "20 of the 25 PDFs .* were downloaded and kept"
        ):
            self.Report._render_qweb_pdf(REPORT, invoices.ids)
        self.assertEqual(self._kept_pdfs() & set(invoices.ids), set(invoices[:20].ids))
        api_calls = [path for path in self.fake.pdf_calls() if path.startswith("api/")]
        # Asked once each, a single wait while InvoiceXpress generates them, and
        # once again: far from the limit.
        self.assertEqual(len(api_calls), 40)
        self.assertEqual(self.wait.call_count, 1)

    def test_request_limit_while_downloading_pdfs(self):
        """The limit is reached half way (other requests of the account): the
        PDFs downloaded until then are kept."""
        self.env["ir.config_parameter"].sudo().set_param(
            "pms_l10n_pt_account_invoicexpress.pdf_downloads_per_request", "30"
        )
        invoices = self._many_certified(30)
        original = self.fake._pdf
        calls = []

        def pdf_with_limit(document_id):
            calls.append(document_id)
            if len(calls) > 40:
                return FakeResponse(429, text="Too Many Requests")
            return original(document_id)

        with patch.object(self.fake, "_pdf", pdf_with_limit):
            with self.assertRaisesRegex(
                UserError, "(?s)too many requests.*10 of the 30 PDFs"
            ):
                self.Report._render_qweb_pdf(REPORT, invoices.ids)
        self.assertEqual(self._kept_pdfs() & set(invoices.ids), set(invoices[:10].ids))

    def test_without_credentials_no_pdf_at_all(self):
        """The key was emptied after certifying: still no Odoo PDF."""
        invoice = self._certified()
        self.company.invoicexpress_api_key = False
        self.env.invalidate_all()
        with self.assertRaisesRegex(UserError, "can only come from InvoiceXpress"):
            self.Report._render_qweb_pdf(REPORT, invoice.ids)
        self.assertFalse(self.fake.pdf_calls())
