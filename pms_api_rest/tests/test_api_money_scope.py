# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import datetime

from odoo.exceptions import AccessDenied
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.base_rest.controllers.main import _PseudoCollection
from odoo.addons.component.core import WorkContext
from odoo.addons.pms.tests.common import TestPms

REF = "MONEYSCOPE"


@tagged("post_install", "-at_install")
class TestApiMoneyScope(TestPms, AccountTestInvoicingCommon):
    """A user of one property cannot list, count, move money to or invoice
    from another property through transactions, cash sessions or the edition
    of an invoice."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(user=cls.env["res.users"].browse(1))
        cls.company = cls.company_data["company"]
        cls.property_by_name = {}
        cls.bank_by_property = {}
        cls.cash_by_property = {}
        cls.room_type_by_property = {}
        for index in (1, 2):
            simplified = cls.env["account.journal"].create(
                {
                    "name": f"Money simplified {index}",
                    "code": f"MSS{index}",
                    "type": "sale",
                    "company_id": cls.company.id,
                }
            )
            pms_property = cls.env["pms.property"].create(
                {
                    "name": f"Money property {index}",
                    "company_id": cls.company.id,
                    "default_pricelist_id": cls.pricelist1.id,
                    "journal_simplified_invoice_id": simplified.id,
                }
            )
            cls.bank_by_property[pms_property] = cls.env["account.journal"].create(
                {
                    "name": f"Money bank {index}",
                    "code": f"MSB{index}",
                    "type": "bank",
                    "company_id": cls.company.id,
                    "pms_property_ids": [(6, 0, pms_property.ids)],
                }
            )
            cls.cash_by_property[pms_property] = cls.env["account.journal"].create(
                {
                    "name": f"Money cash {index}",
                    "code": f"MSC{index}",
                    "type": "cash",
                    "company_id": cls.company.id,
                    "pms_property_ids": [(6, 0, pms_property.ids)],
                }
            )
            room_type = cls.env["pms.room.type"].create(
                {
                    "pms_property_ids": [pms_property.id],
                    "name": f"Money room type {index}",
                    "default_code": f"MRT{index}",
                    "class_id": cls.room_type_class1.id,
                    "list_price": 40,
                }
            )
            cls.env["pms.room"].create(
                {
                    "pms_property_id": pms_property.id,
                    "name": f"Money room {index}",
                    "room_type_id": room_type.id,
                    "capacity": 2,
                }
            )
            cls.room_type_by_property[pms_property] = room_type
            cls.property_by_name[index] = pms_property
        cls.own_property = cls.property_by_name[1]
        cls.other_property = cls.property_by_name[2]
        cls.shared_bank = cls.env["account.journal"].create(
            {
                "name": "Money shared bank",
                "code": "MSSH",
                "type": "bank",
                "company_id": cls.company.id,
                "pms_property_ids": [
                    (6, 0, (cls.own_property | cls.other_property).ids)
                ],
            }
        )
        cls.env.user.write(
            {
                "company_ids": [(4, cls.company.id)],
                "pms_property_ids": [(4, cls.own_property.id)],
                "pms_property_id": cls.own_property.id,
            }
        )
        cls.env.user.pms_property_ids = [(3, cls.other_property.id)]
        cls.payer = cls.env["res.partner"].create(
            {
                "name": "Money payer",
                "vat": "45224522J",
                "country_id": cls.env.ref("base.es").id,
                "city": "Madrid",
                "zip": "28013",
                "street": "Calle Falsa 1",
            }
        )
        cls.sale_channel = cls.env["pms.sale.channel"].create(
            {"name": "Money door", "channel_type": "direct"}
        )

    def _service(self, usage):
        collection = _PseudoCollection("pms.services", self.env)
        work = WorkContext(
            model_name="rest.service.registration", collection=collection
        )
        return work.component(usage=usage)

    def _payment(self, journal, pms_property=None, amount=10.0):
        payment = self.env["account.payment"].create(
            {
                "amount": amount,
                "payment_type": "inbound",
                "partner_type": "customer",
                "journal_id": journal.id,
                "partner_id": self.payer.id,
                "ref": REF,
                "date": datetime.date.today(),
            }
        )
        if pms_property:
            payment.pms_property_id = pms_property
        payment.action_post()
        return payment

    def _transactions(self, **values):
        values.setdefault("filter", REF)
        values.setdefault("limit", 50)
        values.setdefault("offset", 0)
        param = self.env.datamodels["pms.transaction.search.param"](**values)
        return self._service("transactions").get_transactions(param)

    # GET /api/transactions

    def test_transactions_without_a_property_are_those_of_the_user(self):
        own = self._payment(self.bank_by_property[self.own_property])
        foreign = self._payment(self.bank_by_property[self.other_property])
        result = self._transactions(pmsPropertyId=0)
        found = [transaction.id for transaction in result.transactions]
        self.assertIn(own.id, found)
        self.assertNotIn(foreign.id, found)
        self.assertEqual(result.totalTransactions, 1)

    def test_transactions_of_another_company_are_left_out(self):
        other_company = self.company_data_2["company"]
        other_bank = self.env["account.journal"].create(
            {
                "name": "Money bank other company",
                "code": "MSOC",
                "type": "bank",
                "company_id": other_company.id,
            }
        )
        own = self._payment(self.bank_by_property[self.own_property])
        foreign = self._payment(other_bank)
        self.assertFalse(foreign.pms_property_id)
        self.env.user.company_ids = [(3, other_company.id)]
        found = [t.id for t in self._transactions(pmsPropertyId=0).transactions]
        self.assertIn(own.id, found)
        self.assertNotIn(foreign.id, found)

    def test_a_journal_of_another_property_is_refused_even_empty(self):
        self._payment(self.bank_by_property[self.other_property])
        with self.assertRaises(AccessDenied):
            self._transactions(
                pmsPropertyId=self.own_property.id,
                transactionMethodId=self.bank_by_property[self.other_property].id,
                limit=1,
                offset=1000,
            )

    def test_a_shared_journal_lists_the_payments_of_the_user_only(self):
        own = self._payment(self.shared_bank, self.own_property, amount=10)
        foreign = self._payment(self.shared_bank, self.other_property, amount=99)
        for values in (
            {"pmsPropertyId": self.own_property.id},
            {
                "pmsPropertyId": self.own_property.id,
                "transactionMethodId": self.shared_bank.id,
            },
        ):
            with self.subTest(**values):
                result = self._transactions(**values)
                found = [transaction.id for transaction in result.transactions]
                self.assertIn(own.id, found)
                self.assertNotIn(foreign.id, found)
                self.assertEqual(result.total, 10)

    def test_the_own_journal_is_served_as_before(self):
        own = self._payment(self.bank_by_property[self.own_property])
        result = self._transactions(
            pmsPropertyId=self.own_property.id,
            transactionMethodId=self.bank_by_property[self.own_property].id,
        )
        self.assertEqual([t.id for t in result.transactions], own.ids)

    # POST /api/transactions

    def _transfer_info(self, destination):
        return self.env.datamodels["pms.transaction.info"](
            transactionType="internal_transfer",
            journalId=self.bank_by_property[self.own_property].id,
            destinationJournalId=destination.id,
            amount=5.0,
            date=datetime.date.today().isoformat(),
            reference=REF,
        )

    def test_money_cannot_be_transferred_to_another_property(self):
        service = self._service("transactions")
        with self.assertRaises(AccessDenied):
            service.create_transaction(
                self._transfer_info(self.bank_by_property[self.other_property])
            )
        self.assertTrue(
            service.create_transaction(self._transfer_info(self.shared_bank))
        )

    # GET and POST /api/transactions/cash-register

    def test_the_cash_of_another_property_is_refused(self):
        service = self._service("transactions")
        foreign_cash = self.cash_by_property[self.other_property]
        own_cash = self.cash_by_property[self.own_property]
        search = self.env.datamodels["pms.cash.register.search.param"]
        action = self.env.datamodels["pms.cash.register.action"]
        with self.assertRaises(AccessDenied):
            service.get_cash_register(search(journalId=foreign_cash.id))
        for pms_property, journal in (
            (self.own_property, foreign_cash),
            (self.other_property, own_cash),
        ):
            with self.subTest(property=pms_property.name, journal=journal.name):
                with self.assertRaises(AccessDenied):
                    service.cash_register(
                        action(
                            action="open",
                            pmsPropertyId=pms_property.id,
                            journalId=journal.id,
                            amount=0.0,
                            forceAction=False,
                        )
                    )
        self.assertFalse(
            self.env["account.bank.statement"].search(
                [("journal_id", "=", foreign_cash.id)]
            )
        )
        result = service.cash_register(
            action(
                action="open",
                pmsPropertyId=self.own_property.id,
                journalId=own_cash.id,
                amount=0.0,
                forceAction=False,
            )
        )
        self.assertTrue(result.result)
        self.assertEqual(
            service.get_cash_register(search(journalId=own_cash.id)).state, "open"
        )

    # PATCH /api/invoices/p/{id}

    def _folio(self, pms_property, days_ahead=10):
        checkin = datetime.date.today() + datetime.timedelta(days=days_ahead)
        reservation = self.env["pms.reservation"].create(
            {
                "pms_property_id": pms_property.id,
                "checkin": checkin,
                "checkout": checkin + datetime.timedelta(days=2),
                "adults": 1,
                "room_type_id": self.room_type_by_property[pms_property].id,
                "partner_id": self.payer.id,
                "sale_channel_origin_id": self.sale_channel.id,
            }
        )
        return reservation.folio_id

    def _invoice_info(self, invoice, new_folio):
        line_info = self.env.datamodels["pms.invoice.line.info"]
        move_lines = [
            line_info(
                id=line.id,
                name=line.name,
                quantity=line.quantity,
                # Served as null when no folio line backs the line.
                saleLineId=line.folio_line_ids[:1].id or None,
            )
            for line in invoice.invoice_line_ids.filtered(
                lambda line: line.display_type == "product"
            )
        ]
        new_line = new_folio.sale_line_ids.filtered(lambda line: not line.display_type)[
            :1
        ]
        move_lines.append(line_info(name="Added", quantity=1, saleLineId=new_line.id))
        return self.env.datamodels["pms.invoice.info"](moveLines=move_lines)

    def _draft_invoice(self):
        invoice = self._folio(self.own_property)._create_invoices()
        invoice = invoice.filtered(lambda move: move.move_type == "out_invoice")
        self.assertEqual(invoice.pms_property_id, self.own_property)
        return invoice

    def test_an_invoice_edit_cannot_pull_lines_of_another_property(self):
        invoice = self._draft_invoice()
        service = self._service("invoices")
        foreign_folio = self._folio(self.other_property)
        with self.assertRaises(AccessDenied):
            service._get_invoice_lines_commands(
                invoice, self._invoice_info(invoice, foreign_folio)
            )
        # Not even when the user works at both properties: the invoice is of
        # one of them.
        self.env.user.pms_property_ids = [(4, self.other_property.id)]
        with self.assertRaises(AccessDenied):
            service._get_invoice_lines_commands(
                invoice, self._invoice_info(invoice, foreign_folio)
            )

    def test_an_invoice_edit_takes_lines_of_its_property_as_before(self):
        invoice = self._draft_invoice()
        other_folio = self._folio(self.own_property, days_ahead=20)
        commands = self._service("invoices")._get_invoice_lines_commands(
            invoice, self._invoice_info(invoice, other_folio)
        )
        added = [command for command in commands if command[0] == 0]
        self.assertTrue(added)

    def test_an_invoice_edit_keeps_lines_that_no_folio_line_backs(self):
        # A line added to the invoice by hand has no folio line. The legacy
        # front-end sends it back as it was served, without a sale line,
        # together with the lines it adds: that is no reason to refuse them.
        invoice = self._draft_invoice()
        invoice.write(
            {
                "invoice_line_ids": [
                    (
                        0,
                        0,
                        {
                            "name": "Added by hand",
                            "quantity": 1,
                            "price_unit": 10.0,
                            "account_id": self.company_data[
                                "default_account_revenue"
                            ].id,
                        },
                    )
                ]
            }
        )
        by_hand = invoice.invoice_line_ids.filtered(
            lambda line: line.name == "Added by hand"
        )
        self.assertEqual(by_hand.display_type, "product")
        self.assertFalse(by_hand.folio_line_ids)
        other_folio = self._folio(self.own_property, days_ahead=20)
        commands = self._service("invoices")._get_invoice_lines_commands(
            invoice, self._invoice_info(invoice, other_folio)
        )
        added = [command for command in commands if command[0] == 0]
        self.assertTrue(added)
        self.assertNotIn((2, by_hand.id), commands)
