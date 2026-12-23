# Copyright 2026 Roomdoo - Commit[Sun]
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import SUPERUSER_ID
from odoo.exceptions import AccessError
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

REPORT = "roomdoo_invoices_exporter.invoice_payment_report"


@tagged("post_install", "-at_install")
class TestInvoicePaymentReportAccess(AccountTestInvoicingCommon):
    """The report reads the invoices with sudo, and the ids come from the
    request: it must refuse the invoices that the user cannot read."""

    @classmethod
    def setUpClass(cls, chart_template_ref=None):
        super().setUpClass(chart_template_ref=chart_template_ref)
        company = cls.company_data["company"]
        properties = cls.env["pms.property"].sudo()
        cls.pms_property1 = properties.create(
            {"name": "Property 1", "company_id": company.id}
        )
        cls.pms_property2 = properties.create(
            {"name": "Property 2", "company_id": company.id}
        )
        cls.own_invoice = cls._create_invoice(cls.pms_property1)
        cls.other_invoice = cls._create_invoice(cls.pms_property2)
        users = cls.env["res.users"].sudo().with_context(no_reset_password=True)
        # A billing user that works at the first property only
        cls.hotel_user = users.create(
            {
                "name": "Hotel user",
                "login": "hotel_user",
                "company_id": company.id,
                "company_ids": [(6, 0, company.ids)],
                "pms_property_ids": [(6, 0, cls.pms_property1.ids)],
                "pms_property_id": cls.pms_property1.id,
                "groups_id": [
                    (
                        6,
                        0,
                        [
                            cls.env.ref("base.group_user").id,
                            cls.env.ref("account.group_account_invoice").id,
                        ],
                    )
                ],
            }
        )
        cls.portal_user = users.create(
            {
                "name": "Portal user",
                "login": "portal_user",
                "company_id": company.id,
                "company_ids": [(6, 0, company.ids)],
                "groups_id": [(6, 0, cls.env.ref("base.group_portal").ids)],
            }
        )

    @classmethod
    def _create_invoice(cls, pms_property):
        invoice = cls.init_invoice("out_invoice", amounts=[100.0], post=True)
        invoice.sudo().pms_property_id = pms_property
        return invoice

    def _render(self, user, invoices):
        # As the report controller does: the report is fetched with sudo
        report = (
            self.env["ir.actions.report"].with_user(user)._get_report_from_name(REPORT)
        )
        return report._render_xlsx(REPORT, invoices.ids, data=None)

    def test_hotel_user_exports_own_invoice(self):
        content, report_format = self._render(self.hotel_user, self.own_invoice)
        self.assertEqual(report_format, "xlsx")
        self.assertTrue(content)

    def test_invoice_of_another_property_is_refused(self):
        for invoices in (self.other_invoice, self.own_invoice | self.other_invoice):
            with self.subTest(invoices=invoices.ids), self.assertRaises(AccessError):
                self._render(self.hotel_user, invoices)

    def test_portal_user_is_refused(self):
        with self.assertRaises(AccessError):
            self._render(self.portal_user, self.own_invoice)

    def test_superuser_exports_any_invoice(self):
        # The invoices API renders the report as the superuser
        invoices = self.own_invoice | self.other_invoice
        content, report_format = (
            self.env["ir.actions.report"]
            .with_user(SUPERUSER_ID)
            ._render(REPORT, invoices.ids)
        )
        self.assertEqual(report_format, "xlsx")
        self.assertTrue(content)

    def test_spoofed_active_model_is_refused(self):
        # The records are browsed in the model of the context: other records
        # that the user can read are not exported as if they were invoices.
        report_model = (
            self.env["report.roomdoo_invoices_exporter.invoice_payment_report"]
            .with_user(self.hotel_user)
            .with_context(active_model="res.partner")
        )
        with self.assertRaises(AccessError):
            report_model.create_xlsx_report(self.hotel_user.partner_id.ids, None)
