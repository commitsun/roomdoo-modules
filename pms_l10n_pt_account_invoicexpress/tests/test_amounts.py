from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import InvoicexpressBridgeCase


@tagged("post_install", "-at_install")
class TestInvoicexpressAmounts(InvoicexpressBridgeCase):
    def test_net_unit_price_total_matches(self):
        """Net unit price at 6, 13 and 23 %: the InvoiceXpress total is Odoo's."""
        cases = [
            (self.product_night, 1, 45.0, 0.0),
            (self.product_night, 3, 45.0, 0.0),
            (self.product_night, 7, 45.0, 0.0),
            (self.product_night, 7, 63.33, 15.0),
            (self.product_meal, 1, 1.5, 0.0),
            (self.product_meal, 3, 12.5, 0.0),
            (self.product_surf, 1, 0.99, 0.0),
            (self.product_surf, 3, 45.0, 10.0),
            (self.product_surf, 7, 3.5, 0.0),
        ]
        for product, quantity, price, discount in cases:
            with self.subTest(
                product=product.name, quantity=quantity, price=price, discount=discount
            ):
                invoice = self._invoice([(product, quantity, price, discount)])
                invoice.action_post()
                document = self._document(invoice)
                self.assertEqual(document["total"], invoice.amount_total)
                item = document["payload"]["invoice"]["items"][0]
                rate = product.taxes_id.amount
                self.assertAlmostEqual(
                    item["unit_price"], round(price / (1 + rate / 100.0), 4), places=6
                )
                self.assertEqual(item["quantity"], quantity)
                self.assertEqual(item["discount"], discount)
                self.assertEqual(item["tax"]["value"], rate)

    def test_mixed_rates_total_matches(self):
        invoice = self._invoice(
            [
                (self.product_night, 7, 45.0),
                (self.product_surf, 2, 45.0),
                (self.product_meal, 3, 12.5, 10.0),
            ]
        )
        invoice.action_post()
        self.assertEqual(invoice.amount_total, 438.75)
        self.assertEqual(self._document(invoice)["total"], invoice.amount_total)
        self.assertEqual(invoice.name, "FT S/1")

    def test_half_cent_tie_blocked(self):
        """3 x 12.50 with 5 % off is 35.625: Odoo rounds the line up, the net
        price sent gives 35.6248. Blocked before calling, with both totals."""
        invoice = self._invoice(
            [
                (self.product_night, 7, 45.0),
                (self.product_surf, 2, 45.0),
                (self.product_meal, 3, 12.5, 5.0),
            ]
        )
        with self.assertRaisesRegex(UserError, "would be 440.62 instead of 440.63"):
            invoice.action_post()
        self.assertEqual(self.fake.calls, [])

    def test_unit_price_not_rounded_twice(self):
        """The unit price goes with the configured decimals (4 by default)."""
        invoice = self._invoice([(self.product_night, 1, 45.0)])
        invoice.action_post()
        item = self._document(invoice)["payload"]["invoice"]["items"][0]
        self.assertEqual(item["unit_price"], 42.4528)

    def test_total_mismatch_blocked_before_any_call(self):
        """Two taxes on a line: InvoiceXpress would only apply the first one."""
        invoice = self._invoice([(self.product_night, 1, 45.0)])
        invoice.invoice_line_ids.tax_ids = [Command.set((self.iva6 | self.iva23).ids)]
        with self.assertRaisesRegex(UserError, "its total would be"):
            invoice.action_post()
        self.assertEqual(self.fake.calls, [])
        self.assertEqual(invoice.state, "draft")

    def test_unit_price_digits_parameter(self):
        """With 2 decimals 7 nights at 45 would not add up: blocked, nothing sent."""
        self.env["ir.config_parameter"].sudo().set_param(
            "pms_l10n_pt_account_invoicexpress.unit_price_digits", "2"
        )
        invoice = self._invoice([(self.product_night, 7, 45.0)])
        with self.assertRaisesRegex(UserError, "its total would be"):
            invoice.action_post()
        self.assertEqual(self.fake.calls, [])

    def test_invoicexpress_total_differs(self):
        """The total InvoiceXpress returns is checked before finalizing."""
        self.fake.total_offset = 0.01
        invoice = self._invoice([(self.product_surf, 1, 45.0)])
        with self.assertRaisesRegex(UserError, "computed a total of 45.01"):
            invoice.action_post()
        self.assertEqual(invoice.state, "draft")
        self.assertFalse(self.fake.doc_calls(kind="state:finalized"))
        (document,) = self.fake.documents.values()
        self.assertEqual(document["status"], "deleted")
        (row,) = self._registry_rows()
        self.assertEqual(row["state"], "discarded")

    def test_base_and_tax_of_invoicexpress_checked(self):
        """Two nights of 45.00 at 6 %: Odoo rounds the tax line by line (base
        84.90, tax 5.10). The total is the same if InvoiceXpress rounds the
        sum (84.91 and 5.09), but the VAT it declares would not be."""
        self.assertEqual(self.company.tax_calculation_rounding_method, "round_per_line")
        lines = [(self.product_night, 1, 45.0), (self.product_night, 1, 45.0)]
        self.fake.rounding = "document"
        invoice = self._invoice(lines)
        with self.assertRaisesRegex(
            UserError, r"base of 84.91 and taxes of 5.09 .* base is 84.90 and .* 5.10"
        ):
            invoice.action_post()
        self.assertEqual(invoice.state, "draft")
        self.assertFalse(self.fake.doc_calls(kind="state:finalized"))
        (document,) = self.fake.documents.values()
        self.assertEqual((document["total"], document["status"]), (90.0, "deleted"))
        (row,) = self._registry_rows()
        self.assertEqual(row["state"], "discarded")

        self.fake.rounding = "line"
        invoice.action_post()
        self.assertEqual(invoice.name, "FT S/1")
        self.assertAlmostEqual(invoice.amount_untaxed, 84.90, places=2)
        self.assertAlmostEqual(invoice.amount_tax, 5.10, places=2)

    def test_base_and_tax_of_one_line_rounded_alike(self):
        """One line of two nights: both ways of rounding give 84.91 and 5.09."""
        for rounding in ("line", "document"):
            with self.subTest(rounding=rounding):
                self.fake.rounding = rounding
                invoice = self._invoice([(self.product_night, 2, 45.0)])
                invoice.action_post()
                self.assertTrue(invoice.invoicexpress_id)
                self.assertAlmostEqual(invoice.amount_untaxed, 84.91, places=2)
                self.assertAlmostEqual(invoice.amount_tax, 5.09, places=2)

    def test_answer_without_total(self):
        """Without a total in the answers, the check made before calling stands."""
        self.fake.omit_total = True
        invoice = self._invoice([(self.product_surf, 1, 45.0)])
        invoice.action_post()
        self.assertEqual(invoice.name, "FT S/1")
        self.assertEqual(len(self.fake.doc_calls("GET", kind="get")), 1)

    def test_simplified_invoice_small_amount(self):
        invoice = self._invoice(
            [(self.product_surf, 1, 3.5)],
            journal=self.journal_fs,
            partner=self.partner_anonymous,
        )
        invoice.action_post()
        self.assertEqual(self.fake.created_paths(), ["simplified_invoices.json"])
        self.assertEqual(invoice.name, "FS S/1")
        self.assertEqual(self._document(invoice)["total"], 3.5)
