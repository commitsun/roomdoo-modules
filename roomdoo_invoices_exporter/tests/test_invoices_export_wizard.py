# Copyright 2026 Roomdoo - Commit[Sun]
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import base64
from io import BytesIO

from openpyxl import load_workbook

from odoo import Command
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestInvoicesExportWizard(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.company = cls.env.ref("base.main_company")
        if not cls.company.chart_template:
            cls.env["account.chart.template"].try_loading(
                "generic_coa", company=cls.company, install_demo=False
            )
        cls.property = cls.env.ref("pms.main_pms_property")
        cls.partner = cls.env["res.partner"].create(
            {
                "name": "Export customer",
                "vat": "ESA12345674",
                "country_id": cls.env.ref("base.es").id,
            }
        )
        cls.invoice = cls.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": cls.partner.id,
                "invoice_date": "2021-03-10",
                "pms_property_id": cls.property.id,
                "invoice_line_ids": [
                    Command.create(
                        {
                            "name": "Night",
                            "quantity": 1,
                            "price_unit": 100.0,
                            "tax_ids": [Command.clear()],
                        }
                    )
                ],
            }
        )
        cls.invoice.action_post()

    def _export(self, **vals):
        """The rows of the exported sheet, by invoice number."""
        wizard = self.env["roomdoo.invoices.exporter"].create(
            {
                "company_id": self.company.id,
                "date_start": "2021-03-01",
                "date_end": "2021-03-31",
                **vals,
            }
        )
        wizard.export()
        sheet = load_workbook(
            BytesIO(base64.b64decode(wizard.xls_journals_binary))
        ).active
        return {
            row[2]: row
            for row in sheet.iter_rows(min_row=2, values_only=True)
            if row[2]
        }

    def test_vat_without_country_prefix(self):
        rows = self._export(property_ids=[Command.set(self.property.ids)])
        self.assertEqual(rows[self.invoice.name][6], "A12345674")

    def test_no_hotel_chosen_exports_every_hotel(self):
        rows = self._export()
        self.assertIn(self.invoice.name, rows)
