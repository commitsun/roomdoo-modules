from odoo.tests.common import TransactionCase


class TestSelfBill(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.pms_property = cls.env.ref("pms.main_pms_property")
        cls.company = cls.pms_property.company_id
        Journal = cls.env["account.journal"]
        cls.normal_journal = Journal.create(
            {
                "name": "Invoices",
                "code": "TSBN",
                "type": "sale",
                "company_id": cls.company.id,
            }
        )
        cls.self_billed_journal = Journal.create(
            {
                "name": "Self billing",
                "code": "TSBS",
                "type": "sale",
                "company_id": cls.company.id,
            }
        )
        cls.pms_property.journal_normal_invoice_id = cls.normal_journal
        cls.company.self_billed_journal_id = cls.self_billed_journal
        cls.guest = cls.env["res.partner"].create({"name": "Guest"})

    def test_invoice_to_the_company_goes_to_the_self_billed_journal(self):
        self.assertEqual(
            self.pms_property._get_folio_default_journal(self.company.partner_id.id),
            self.self_billed_journal,
        )

    def test_invoice_to_a_guest_keeps_the_normal_journal(self):
        self.assertEqual(
            self.pms_property._get_folio_default_journal(self.guest.id),
            self.normal_journal,
        )

    def test_company_without_self_billed_journal_gets_the_normal_journal(self):
        self.company.self_billed_journal_id = False
        self.assertEqual(
            self.pms_property._get_folio_default_journal(self.company.partner_id.id),
            self.normal_journal,
        )
