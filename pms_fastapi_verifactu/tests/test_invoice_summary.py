from odoo import Command

from odoo.addons.pms_fastapi.schemas.invoice import InvoiceSummary
from odoo.addons.pms_fastapi.tests.common import CommonTestPmsApi


class TestInvoiceSummaryVerifactu(CommonTestPmsApi):
    """The VERI*FACTU state and message of the invoices of the API."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        company = cls.test_company
        if not company.chart_template:
            cls.env["account.chart.template"].try_loading(
                "generic_coa", company=company, install_demo=False
            )
        cls.env.user.write(
            {
                "company_ids": [Command.link(company.id)],
                "company_id": company.id,
            }
        )
        cls.env = cls.env(
            context=dict(cls.env.context, allowed_company_ids=company.ids)
        )
        cls.journal_sale = cls.env["account.journal"].search(
            [("type", "=", "sale"), ("company_id", "=", company.id)], limit=1
        )
        cls.invoice = cls.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": cls.env["res.partner"].create({"name": "Customer"}).id,
                "pms_property_id": cls.test_property.id,
                "journal_id": cls.journal_sale.id,
                "invoice_line_ids": [
                    Command.create(
                        {
                            "name": "Line",
                            "quantity": 1,
                            "price_unit": 100.0,
                            "tax_ids": [Command.clear()],
                        }
                    )
                ],
            }
        )
        # Posted before VERI*FACTU is enabled, so that it is not sent.
        cls.invoice.action_post()
        company.verifactu_enabled = True

    def test_aeat_states_are_given_as_api_states(self):
        self.assertTrue(self.invoice.verifactu_enabled)
        expected = {
            "not_sent": "notSent",
            "sent": "correct",
            "sent_w_errors": "error",
            "incorrect": "error",
            "cancel": "correct",
            "cancel_w_errors": "error",
            "cancel_incorrect": "error",
        }
        for aeat_state, api_state in expected.items():
            self.invoice.aeat_state = aeat_state
            summary = InvoiceSummary.from_account_move(self.invoice)
            self.assertEqual(summary.verifactuState, api_state, aeat_state)

    def test_send_error_is_the_message(self):
        self.invoice.write(
            {"aeat_state": "incorrect", "aeat_send_error": "Wrong tax id"}
        )
        summary = InvoiceSummary.from_account_move(self.invoice)
        self.assertEqual(summary.verifactuMessage, "Wrong tax id")

    def test_nothing_without_verifactu_on_the_invoice(self):
        self.journal_sale.verifactu_enabled = False
        self.invoice.write(
            {"aeat_state": "incorrect", "aeat_send_error": "Wrong tax id"}
        )
        self.assertFalse(self.invoice.verifactu_enabled)
        summary = InvoiceSummary.from_account_move(self.invoice)
        self.assertIsNone(summary.verifactuState)
        self.assertIsNone(summary.verifactuMessage)
