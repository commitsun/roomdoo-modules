import base64
from io import BytesIO

from openpyxl import load_workbook

from odoo import Command, fields
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestCashDailyReport(TransactionCase):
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
        cls.cash = cls.env["account.journal"].create(
            {
                "name": "Hotel cash",
                "code": "HCSH",
                "type": "cash",
                "pms_property_ids": [Command.set(cls.property.ids)],
            }
        )
        cls.cash.inbound_payment_method_line_ids.allowed_on_pms = True
        cls.cash.outbound_payment_method_line_ids.allowed_on_pms = True
        # A journal of no hotel, whose payments are left out of the report.
        cls.bank = cls.env["account.journal"].create(
            {"name": "Company bank", "code": "CBNK", "type": "bank"}
        )
        cls.bank.inbound_payment_method_line_ids.allowed_on_pms = True
        cls.customer = cls.env["res.partner"].create({"name": "Cash customer"})
        cls.supplier = cls.env["res.partner"].create({"name": "Cash supplier"})
        cls.customer_payment = cls._create_payment(
            cls.cash,
            "inbound",
            "customer",
            cls.customer,
            100.0,
            memo="Deposit",
            payment_reference="000980",
        )
        cls.supplier_payment = cls._create_payment(
            cls.cash, "outbound", "supplier", cls.supplier, 30.0, memo="Laundry"
        )
        # The two legs of an internal transfer, linked as 16.0 linked them.
        cls.transfer_out = cls._create_payment(
            cls.cash, "outbound", "supplier", cls.company.partner_id, 20.0
        )
        cls.transfer_in = cls._create_payment(
            cls.bank, "inbound", "customer", cls.company.partner_id, 20.0
        )
        cls.transfer_out.paired_internal_transfer_payment_id = cls.transfer_in
        cls.transfer_in.paired_internal_transfer_payment_id = cls.transfer_out
        (
            cls.customer_payment
            | cls.supplier_payment
            | cls.transfer_out
            | cls.transfer_in
        ).action_post()
        # Cancelled after posting, so it keeps its journal entry.
        cls.cancelled_payment = cls._create_payment(
            cls.cash, "inbound", "customer", cls.customer, 5.0, memo="Cancelled"
        )
        cls.cancelled_payment.action_post()
        cls.cancelled_payment.action_cancel()

    @classmethod
    def _create_payment(
        cls, journal, payment_type, partner_type, partner, amount, **vals
    ):
        return cls.env["account.payment"].create(
            {
                "journal_id": journal.id,
                "payment_method_line_id": (
                    journal.inbound_payment_method_line_ids[:1]
                    if payment_type == "inbound"
                    else journal.outbound_payment_method_line_ids[:1]
                ).id,
                "payment_type": payment_type,
                "partner_type": partner_type,
                "partner_id": partner.id,
                "amount": amount,
                **vals,
            }
        )

    def _export(self):
        today = fields.Date.today()
        wizard = self.env["cash.daily.report.wizard"].create(
            {
                "pms_property_id": self.property.id,
                "date_start": today,
                "date_end": today,
            }
        )
        wizard.export()
        return list(
            load_workbook(BytesIO(base64.b64decode(wizard.xls_binary)))
            .worksheets[0]
            .iter_rows(values_only=True)
        )

    def test_payments_of_the_hotel(self):
        # Only payment rows have a type, in the last column.
        payments = [(r[1], r[2], r[3], r[6], r[7]) for r in self._export() if r[7]]
        self.assertCountEqual(
            payments[1:],
            [
                ("Deposit", "000980", "Cash customer", 100, "Cliente"),
                ("Laundry", "", "Cash supplier", -30, "Proveedor"),
                (None, "", self.company.partner_id.name, -20, "Interna"),
            ],
        )

    def test_default_hotel(self):
        self.env.user.write(
            {
                "pms_property_ids": [Command.link(self.property.id)],
                "pms_property_id": self.property.id,
            }
        )
        wizard = self.env["cash.daily.report.wizard"].create({})
        self.assertEqual(wizard.pms_property_id, self.property)

    def test_total(self):
        rows = self._export()
        (total,) = [r for r in rows if r[4] == "TOTAL"]
        self.assertEqual(total[6], 50)
