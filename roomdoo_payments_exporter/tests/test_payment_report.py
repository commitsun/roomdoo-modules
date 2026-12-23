# Copyright 2026 Roomdoo - Commit[Sun]
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from io import BytesIO

from openpyxl import load_workbook

from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestPaymentReport(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.company = cls.env.ref("base.main_company")
        if not cls.company.chart_template:
            cls.env["account.chart.template"].try_loading(
                "generic_coa", company=cls.company, install_demo=False
            )
        cls.bank = cls.env["account.journal"].search(
            [("company_id", "=", cls.company.id), ("type", "=", "bank")], limit=1
        )
        cls.cash = cls.env["account.journal"].create(
            {"name": "Report cash", "code": "RCSH", "type": "cash"}
        )
        cls.customer = cls.env["res.partner"].create({"name": "Report customer"})
        cls.customer_payment = cls._create_payment(
            cls.bank, "inbound", "customer", cls.customer, memo="Deposit"
        )
        # The two legs of an internal transfer, linked as 16.0 linked them.
        cls.transfer_out = cls._create_payment(
            cls.cash, "outbound", "supplier", cls.company.partner_id
        )
        cls.transfer_in = cls._create_payment(
            cls.bank, "inbound", "customer", cls.company.partner_id
        )
        cls.transfer_out.paired_internal_transfer_payment_id = cls.transfer_in
        cls.transfer_in.paired_internal_transfer_payment_id = cls.transfer_out

    @classmethod
    def _create_payment(cls, journal, payment_type, partner_type, partner, **vals):
        return cls.env["account.payment"].create(
            {
                "journal_id": journal.id,
                "payment_type": payment_type,
                "partner_type": partner_type,
                "partner_id": partner.id,
                "amount": 50.0,
                **vals,
            }
        )

    def _rows(self, payments):
        return self.env["report.roomdoo_payments_exporter.mixin"]._payment_report_rows(
            payments
        )

    def test_customer_payment_row(self):
        (row,) = self._rows(self.customer_payment)
        self.assertEqual(row["type_label"], "Customer payment")
        self.assertEqual(row["partner_name"], "Report customer")
        self.assertEqual(row["ref"], "Deposit")

    def test_type_labels(self):
        expected = {
            ("inbound", "customer"): "Customer payment",
            ("outbound", "customer"): "Customer refund",
            ("outbound", "supplier"): "Supplier payment",
            ("inbound", "supplier"): "Supplier refund",
        }
        for (payment_type, partner_type), label in expected.items():
            payment = self._create_payment(
                self.bank, payment_type, partner_type, self.customer
            )
            self.assertEqual(self._rows(payment)[0]["type_label"], label)

    def test_internal_transfer_legs(self):
        rows = self._rows(self.transfer_out | self.transfer_in)
        self.assertEqual([r["type_label"] for r in rows], ["Internal transfer"] * 2)
        self.assertEqual([r["partner_name"] for r in rows], ["", ""])

    def test_excel_report(self):
        content, _report_type = self.env["ir.actions.report"]._render_xlsx(
            "roomdoo_payments_exporter.action_report_payments_xlsx",
            (self.customer_payment | self.transfer_out).ids,
            None,
        )
        sheet = load_workbook(BytesIO(content)).active
        rows = list(sheet.iter_rows(values_only=True))
        self.assertEqual(rows[0][2], "Type")
        self.assertEqual(
            [row[2] for row in rows[1:]], ["Customer payment", "Internal transfer"]
        )

    def test_pdf_report(self):
        html, _report_type = self.env["ir.actions.report"]._render_qweb_html(
            "roomdoo_payments_exporter.action_report_payments_pdf",
            (self.customer_payment | self.transfer_out).ids,
        )
        self.assertIn(b"Customer payment", html)
        self.assertIn(b"Internal transfer", html)
        self.assertIn(b"Deposit", html)
