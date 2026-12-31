from datetime import timedelta

import requests

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import InvoicexpressBridgeCase


@tagged("post_install", "-at_install")
class TestInvoicexpressDocumentType(InvoicexpressBridgeCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.availability_plan = cls.env["pms.availability.plan"].create(
            {"name": "Test IX plan"}
        )
        cls.pricelist = cls.env["product.pricelist"].create(
            {
                "name": "Test IX pricelist",
                "availability_plan_id": cls.availability_plan.id,
                "is_pms_available": True,
            }
        )
        cls.pms_property = cls.env["pms.property"].create(
            {
                "name": "Test IX property",
                "company_id": cls.company.id,
                "default_pricelist_id": cls.pricelist.id,
                "journal_normal_invoice_id": cls.journal_ft.id,
                "journal_simplified_invoice_id": cls.journal_fs.id,
            }
        )
        cls.room_type_class = cls.env["pms.room.type.class"].create(
            {"name": "Test IX class", "default_code": "TXIXC"}
        )
        cls.room_type_a = cls._create_room_type("Test IX double", "TXIXA", 30.0)
        cls.room_type_b = cls._create_room_type("Test IX suite", "TXIXB", 40.0)
        cls.channel = cls.env["pms.sale.channel"].create(
            {"name": "Test IX door", "channel_type": "direct"}
        )

    @classmethod
    def _create_room_type(cls, name, code, price):
        room_type = cls.env["pms.room.type"].create(
            {
                "pms_property_ids": [Command.set(cls.pms_property.ids)],
                "name": name,
                "default_code": code,
                "class_id": cls.room_type_class.id,
                "list_price": price,
            }
        )
        room_type.product_id.taxes_id = [Command.set(cls.iva6.ids)]
        cls.env["pms.room"].create(
            {
                "pms_property_id": cls.pms_property.id,
                "name": f"{name} room",
                "room_type_id": room_type.id,
                "capacity": 2,
            }
        )
        return room_type

    def _reservation(self, room_type, folio=None, checkin=None):
        checkin = checkin or fields.Date.today()
        vals = {
            "checkin": checkin,
            "checkout": checkin + timedelta(days=1),
            "adults": 2,
            "pms_property_id": self.pms_property.id,
            "room_type_id": room_type.id,
            "partner_id": self.partner_pt.id,
            "sale_channel_origin_id": self.channel.id,
        }
        if folio:
            vals["folio_id"] = folio.id
        return self.env["pms.reservation"].create(vals)

    def _folio_payment(self, folio, amount):
        payment = self.env["account.payment"].create(
            {
                "payment_type": "inbound",
                "partner_type": "customer",
                "journal_id": self.bank_journal.id,
                "amount": amount,
                "partner_id": folio.partner_id.id,
                "folio_ids": [Command.link(folio.id)],
            }
        )
        payment.action_post()
        return payment

    def _invoice_folio(self, folio, lines=None):
        """Invoice the folio to its customer, as reception does.

        Without a customer pms invoices to the generic contact, in the
        simplified invoice journal.
        """
        lines_to_invoice = lines and {line.id: line.product_uom_qty for line in lines}
        return folio._create_invoices(
            lines_to_invoice=lines_to_invoice or False,
            partner_invoice_id=self.partner_pt.id,
        )

    def _room_lines(self, folio):
        return folio.sale_line_ids.filtered(lambda line: not line.display_type)

    def test_paid_folio_gives_invoice_receipt(self):
        """Paid once reconciled at validation: FR, created after reconciling."""
        folio = self._reservation(self.room_type_a).folio_id
        self._folio_payment(folio, folio.amount_total)
        invoice = self._invoice_folio(folio)
        invoice.action_post()
        self.assertEqual(invoice.payment_state, "paid")
        self.assertEqual(invoice.invoicexpress_doc_type, "invoice_receipt")
        self.assertEqual(self.fake.created_paths(), ["invoice_receipts.json"])
        self.assertEqual(invoice.name, "FR S/1")
        self.assertEqual(self._document(invoice)["status"], "settled")

    def test_partial_payment_gives_invoice(self):
        folio = self._reservation(self.room_type_a).folio_id
        self._folio_payment(folio, folio.amount_total / 2)
        invoice = self._invoice_folio(folio)
        invoice.action_post()
        self.assertEqual(invoice.payment_state, "partial")
        self.assertEqual(self.fake.created_paths(), ["invoices.json"])
        self.assertEqual(invoice.name, "FT S/1")

    def test_unpaid_folio_gives_invoice(self):
        folio = self._reservation(self.room_type_a).folio_id
        invoice = self._invoice_folio(folio)
        invoice.action_post()
        self.assertEqual(invoice.payment_state, "not_paid")
        self.assertEqual(invoice.invoicexpress_doc_type, "invoice")
        self.assertEqual(self.fake.created_paths(), ["invoices.json"])

    def test_two_invoices_of_one_folio(self):
        """Only the invoice that the payment matches becomes an FR."""
        folio = self._reservation(self.room_type_a).folio_id
        self._reservation(self.room_type_b, folio=folio)
        line_a, line_b = self._room_lines(folio).sorted(lambda line: line.price_total)
        self._folio_payment(folio, line_b.price_total)
        invoice_a = self._invoice_folio(folio, line_a)
        invoice_a.action_post()
        invoice_b = self._invoice_folio(folio, line_b)
        invoice_b.action_post()
        self.assertEqual(invoice_a.invoicexpress_doc_type, "invoice")
        self.assertEqual(invoice_b.invoicexpress_doc_type, "invoice_receipt")
        self.assertEqual(
            self.fake.created_paths(), ["invoices.json", "invoice_receipts.json"]
        )
        self.assertEqual((invoice_a.name, invoice_b.name), ("FT S/1", "FR S/1"))

    def test_journal_without_receipt_option(self):
        """Unticking the option is 'FT for everything'."""
        self.journal_ft.invoicexpress_receipt_if_paid = False
        folio = self._reservation(self.room_type_a).folio_id
        self._folio_payment(folio, folio.amount_total)
        invoice = self._invoice_folio(folio)
        invoice.action_post()
        self.assertEqual(invoice.payment_state, "paid")
        self.assertEqual(self.fake.created_paths(), ["invoices.json"])
        self.assertEqual(invoice.name, "FT S/1")

    def test_paying_later_calls_nothing(self):
        """Paying an FT afterwards does not touch InvoiceXpress (no settled)."""
        folio = self._reservation(self.room_type_a).folio_id
        invoice = self._invoice_folio(folio)
        invoice.action_post()
        calls = len(self.fake.calls)
        folio.do_payment(
            payment_method_line=self.bank_journal.inbound_payment_method_line_ids[0],
            user=self.env.user,
            amount=folio.amount_total,
            folio=folio,
            partner=folio.partner_id,
        )
        # Tracking runs on precommit: that is where the original asked for
        # the settled state.
        self.env.cr.flush()
        self.assertEqual(invoice.payment_state, "paid")
        self.assertEqual(len(self.fake.calls), calls)

    def test_receipt_reconciled_does_not_settle(self):
        folio = self._reservation(self.room_type_a).folio_id
        self._folio_payment(folio, folio.amount_total)
        invoice = self._invoice_folio(folio)
        invoice.action_post()
        self.env.cr.flush()
        self.assertFalse(self.fake.doc_calls(kind="state:settled"))

    def test_invoice_receipt_certified_before_its_payment_was_undone(self):
        """The answer to the certification of an FR was lost, and the payment
        is no longer applied when trying again: the FR is linked (it is a
        legal document), and the invoice tells that it is not paid."""
        folio = self._reservation(self.room_type_a).folio_id
        payment = self._folio_payment(folio, folio.amount_total)
        invoice = self._invoice_folio(folio)
        self.fake.fail(
            "PUT", r"change-state", requests.exceptions.Timeout(), apply_first=True
        )
        with self.assertRaises(UserError):
            invoice.action_post()
        (document,) = self.fake.documents.values()
        self.assertEqual(document["status"], "settled")
        payment.action_draft()
        payment.action_cancel()
        invoice.action_post()
        self.assertEqual(invoice.payment_state, "not_paid")
        self.assertEqual(invoice.invoicexpress_id, str(document["id"]))
        self.assertEqual(invoice.invoicexpress_doc_type, "invoice_receipt")
        self.assertEqual(len(self.fake.doc_calls(kind="create")), 1)
        note = "as an invoice-receipt in an earlier attempt, when it was paid"
        self.assertTrue(
            any(note in message.body for message in invoice.message_ids),
            "The chatter of the invoice must tell that the FR is not paid.",
        )
        (row,) = self._registry_rows()
        self.assertEqual(row["state"], "finalized")
        self.assertIn(note, row["note"] or "")

    def test_invoice_certified_before_it_was_paid(self):
        """The reverse: an FT certified in a lost attempt stays an FT when
        the invoice is paid before trying again, and the invoice says so."""
        folio = self._reservation(self.room_type_a).folio_id
        invoice = self._invoice_folio(folio)
        self.fake.fail(
            "PUT", r"change-state", requests.exceptions.Timeout(), apply_first=True
        )
        with self.assertRaises(UserError):
            invoice.action_post()
        self._folio_payment(folio, folio.amount_total)
        invoice.action_post()
        self.assertEqual(invoice.payment_state, "paid")
        self.assertEqual(invoice.invoicexpress_doc_type, "invoice")
        self.assertEqual(self.fake.created_paths(), ["invoices.json"])
        self.assertEqual(invoice.name, "FT S/1")
        note = "as an invoice in an earlier attempt, before it was paid"
        self.assertTrue(any(note in message.body for message in invoice.message_ids))

    def test_names_unique_in_one_journal(self):
        """FR, FT, FR and one dated earlier, in one journal: no sequence error.

        Only the names in Odoo: the fake does not apply the chronology of
        the series here, and InvoiceXpress refuses the FT dated earlier (see
        test_date_before_the_series_refused_by_invoicexpress).
        """
        today = fields.Date.today()
        names = []
        for night, (paid, invoice_date) in enumerate(
            (
                (True, today),
                (False, today),
                (True, today),
                (False, today - timedelta(days=3)),
            )
        ):
            # One room of each type: one night each.
            checkin = today + timedelta(days=night)
            folio = self._reservation(self.room_type_a, checkin=checkin).folio_id
            if paid:
                self._folio_payment(folio, folio.amount_total)
            invoice = self._invoice_folio(folio)
            invoice.invoice_date = invoice_date
            invoice.action_post()
            names.append(invoice.name)
        self.assertEqual(names, ["FR S/1", "FT S/1", "FR S/2", "FT S/2"])

    def test_batch_validation_in_one_call(self):
        """Several invoices validated together get their own numbers.

        After a first FR, Odoo names the next ones FR S/2, FR S/3... before
        InvoiceXpress numbers them: a number coming back must never be the
        temporary name of an invoice of the batch not renamed yet.
        """
        folio = self._reservation(self.room_type_a).folio_id
        self._folio_payment(folio, folio.amount_total)
        first = self._invoice_folio(folio)
        first.action_post()
        self.assertEqual(first.name, "FR S/1")
        invoices = self.env["account.move"]
        today = fields.Date.today()
        for night, paid in enumerate((False, True, False), start=1):
            checkin = today + timedelta(days=night)
            folio = self._reservation(self.room_type_a, checkin=checkin).folio_id
            if paid:
                self._folio_payment(folio, folio.amount_total)
            invoices |= self._invoice_folio(folio)
        invoices.action_post()
        self.assertEqual(
            sorted(invoices.mapped("name")), ["FR S/2", "FT S/1", "FT S/2"]
        )

    def test_batch_with_the_invoicexpress_series_ahead(self):
        """The series of InvoiceXpress is ahead of the journal (a document
        issued elsewhere): the numbers coming back are the temporary names of
        the next invoices of the batch, which must not stop it."""
        first = self._invoice([(self.product_surf, 1, 45.0)])
        first.action_post()
        self.assertEqual(first.name, "FT S/1")
        self.fake.counters["invoice"] += 1
        second = self._invoice([(self.product_surf, 1, 45.0)])
        third = self._invoice([(self.product_surf, 2, 45.0)])
        (second | third).action_post()
        self.assertEqual((second.name, third.name), ("FT S/3", "FT S/4"))
        self.assertEqual(second.payment_reference, "FT S/3")
        self.assertEqual(len(self.fake.doc_calls(kind="create")), 3)

    def test_batch_reversal_when_journals_share_the_credit_note_series(self):
        """Both journals issue credit notes in one InvoiceXpress series: the
        cancellation of several invoices at once (down payments of a folio,
        the wizard) gets numbers ahead of the journal."""
        first, second, third = (
            self._invoice([(self.product_surf, quantity, 45.0)])
            for quantity in (1, 2, 3)
        )
        (first | second | third).action_post()
        self.assertEqual(first._reverse_moves(cancel=True).name, "NC S/1")
        simplified = self._invoice(
            [(self.product_surf, 1, 45.0)], journal=self.journal_fs
        )
        simplified.action_post()
        self.assertEqual(simplified._reverse_moves(cancel=True).name, "NC S/2")
        credit_notes = (second | third)._reverse_moves(cancel=True)
        self.assertEqual(credit_notes.mapped("name"), ["NC S/3", "NC S/4"])
        self.assertEqual(
            credit_notes.mapped("reversed_entry_id.invoicexpress_id"),
            [second.invoicexpress_id, third.invoicexpress_id],
        )
        self.assertEqual({second.payment_state, third.payment_state}, {"reversed"})

    def test_simplified_journal_gives_simplified_invoice(self):
        invoice = self._invoice(
            [(self.product_surf, 1, 2.5)],
            journal=self.journal_fs,
            partner=self.partner_anonymous,
        )
        invoice.action_post()
        self.assertEqual(self.fake.created_paths(), ["simplified_invoices.json"])
        self.assertEqual(invoice.name, "FS S/1")

    def test_credit_note_on_cancellation(self):
        """A full reversal (cancel in the app) is an NC tied to its invoice."""
        invoice = self._invoice([(self.product_surf, 1, 45.0)])
        invoice.action_post()
        today = fields.Date.today()
        credit_note = invoice._reverse_moves(
            [{"invoice_date": today, "date": today}], cancel=True
        )
        self.assertEqual(credit_note.invoicexpress_doc_type, "credit_note")
        self.assertEqual(credit_note.name, "NC S/1")
        payload = self._document(credit_note)["payload"]["invoice"]
        self.assertEqual(payload["owner_invoice_id"], invoice.invoicexpress_id)
        self.env.cr.flush()
        self.assertEqual(credit_note.payment_state, "paid")
        self.assertFalse(self.fake.doc_calls(kind="state:settled"))
