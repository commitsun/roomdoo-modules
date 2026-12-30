from unittest.mock import patch

import requests

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import FakeResponse, InvoicexpressBridgeCase


@tagged("post_install", "-at_install")
class TestInvoicexpressResume(InvoicexpressBridgeCase):
    def _surf_invoice(self, quantity=1):
        return self._invoice([(self.product_surf, quantity, 45.0)])

    def test_proprietary_uid_is_stable(self):
        invoice = self._surf_invoice()
        uid = invoice._pms_ix_proprietary_uid()
        self.assertRegex(uid, r"^ODOO[0-9a-z]{1,20}\d{12}$")
        self.assertTrue(uid.endswith(f"{invoice.id:012d}"))
        self.assertEqual(uid, invoice._pms_ix_proprietary_uid())
        self.fake.fail("POST", r"^invoices\.json$", requests.exceptions.Timeout())
        with self.assertRaises(UserError):
            invoice.action_post()
        invoice.action_post()
        sent = [
            payload["proprietary_uid"]
            for *_, payload in self.fake.doc_calls(kind="create")
        ]
        self.assertEqual(sent, [uid, uid])

    def test_failure_after_create_finalizes_the_draft(self):
        invoice = self._surf_invoice()
        self.fake.fail(
            "PUT", r"change-state", requests.exceptions.Timeout("read timed out")
        )
        with self.assertRaisesRegex(UserError, "did not answer in time"):
            invoice.action_post()
        self.assertEqual(invoice.state, "draft")
        (row,) = self._registry_rows()
        self.assertEqual((row["state"], row["move_id"]), ("draft", invoice.id))
        (document,) = self.fake.documents.values()
        self.assertEqual(document["status"], "draft")

        invoice.action_post()
        self.assertEqual(len(self.fake.doc_calls(kind="create")), 1)
        self.assertEqual(invoice.invoicexpress_id, str(document["id"]))
        self.assertEqual(document["status"], "final")
        self.assertEqual(invoice.name, "FT S/1")
        (row,) = self._registry_rows()
        self.assertEqual(row["state"], "finalized")

    def test_failure_after_finalize_links_the_document(self):
        """The answer of the finalization is lost: the document is certified."""
        invoice = self._surf_invoice()
        self.fake.fail(
            "PUT",
            r"change-state",
            requests.exceptions.ConnectionError("connection reset"),
            apply_first=True,
        )
        with self.assertRaises(UserError):
            invoice.action_post()
        (document,) = self.fake.documents.values()
        self.assertEqual(document["status"], "final")

        invoice.action_post()
        self.assertEqual(len(self.fake.doc_calls(kind="create")), 1)
        self.assertEqual(len(self.fake.doc_calls(kind="state:finalized")), 1)
        self.assertEqual(invoice.invoicexpress_id, str(document["id"]))
        self.assertEqual(invoice.name, "FT S/1")

    def test_failure_after_finalize_in_odoo(self):
        """Certified, then Odoo fails (rename, message...): linked on retry."""
        invoice = self._surf_invoice()
        model = type(invoice)
        original = model._update_values_from_invoicexpress_finalized_response
        attempts = []

        def flaky(move, values):
            attempts.append(move.id)
            if len(attempts) == 1:
                raise UserError("Simulated failure after certification")
            return original(move, values)

        with patch.object(
            model, "_update_values_from_invoicexpress_finalized_response", flaky
        ):
            with self.assertRaisesRegex(UserError, "Simulated failure"):
                invoice.action_post()
            invoice.action_post()
        self.assertEqual(len(self.fake.doc_calls(kind="create")), 1)
        self.assertEqual(len(self.fake.doc_calls(kind="state:finalized")), 1)
        self.assertEqual(invoice.name, "FT S/1")

    def test_certified_with_another_total_is_a_clear_error(self):
        invoice = self._surf_invoice()
        self.fake.fail(
            "PUT", r"change-state", requests.exceptions.Timeout(), apply_first=True
        )
        with self.assertRaises(UserError):
            invoice.action_post()
        (document,) = self.fake.documents.values()
        document["total"] = 50.0
        with self.assertRaisesRegex(UserError, "computed a total of 50.00"):
            invoice.action_post()
        self.assertEqual(len(self.fake.doc_calls(kind="create")), 1)
        self.assertEqual(invoice.state, "draft")

    def test_draft_of_a_changed_invoice_is_replaced(self):
        invoice = self._surf_invoice()
        self.fake.fail("PUT", r"change-state", requests.exceptions.Timeout())
        with self.assertRaises(UserError):
            invoice.action_post()
        invoice.invoice_line_ids.quantity = 2
        invoice.action_post()
        first, second = self.fake.documents.values()
        self.assertEqual(first["status"], "deleted")
        self.assertEqual(second["status"], "final")
        self.assertEqual(invoice.invoicexpress_id, str(second["id"]))
        states = [row["state"] for row in self._registry_rows()]
        self.assertEqual(states, ["discarded", "finalized"])

    def test_certified_then_changed_is_never_issued_again(self):
        invoice = self._surf_invoice()
        self.fake.fail(
            "PUT", r"change-state", requests.exceptions.Timeout(), apply_first=True
        )
        with self.assertRaises(UserError):
            invoice.action_post()
        invoice.invoice_line_ids.quantity = 2
        with self.assertRaisesRegex(UserError, "already certified document S/1"):
            invoice.action_post()
        self.assertEqual(len(self.fake.doc_calls(kind="create")), 1)

    def test_lost_finalization_does_not_say_nothing_was_validated(self):
        """The finalization may have reached InvoiceXpress: the user is told
        to try again as it is, never that nothing was validated."""
        invoice = self._surf_invoice()
        self.fake.fail(
            "PUT", r"change-state", requests.exceptions.Timeout(), apply_first=True
        )
        with self.assertRaisesRegex(
            UserError, "It is not known whether InvoiceXpress certified"
        ) as caught:
            invoice.action_post()
        self.assertNotIn("Nothing was validated", str(caught.exception))
        self.assertIn("Try again without changing the invoice", str(caught.exception))

    def test_customer_corrected_after_a_lost_finalization(self):
        """The document was certified with the old customer data: the
        corrected invoice must not be linked to it."""
        invoice = self._surf_invoice()
        self.fake.fail(
            "PUT", r"change-state", requests.exceptions.Timeout(), apply_first=True
        )
        with self.assertRaises(UserError):
            invoice.action_post()
        (document,) = self.fake.documents.values()
        self.assertEqual(document["status"], "final")
        self.partner_pt.write({"name": "Cliente Corrigido", "vat": "PT999999990"})
        with self.assertRaisesRegex(UserError, "already certified document S/1"):
            invoice.action_post()
        self.assertFalse(invoice.invoicexpress_id)
        self.assertEqual(len(self.fake.doc_calls(kind="create")), 1)

    def test_reference_changed_after_a_lost_finalization(self):
        invoice = self._surf_invoice()
        self.fake.fail(
            "PUT", r"change-state", requests.exceptions.Timeout(), apply_first=True
        )
        with self.assertRaises(UserError):
            invoice.action_post()
        invoice.ref = "Booking 42"
        with self.assertRaisesRegex(UserError, "already certified document S/1"):
            invoice.action_post()
        self.assertEqual(len(self.fake.doc_calls(kind="create")), 1)

    def test_registered_document_not_found(self):
        invoice = self._surf_invoice()
        self.fake.fail("PUT", r"change-state", requests.exceptions.Timeout())
        with self.assertRaises(UserError):
            invoice.action_post()
        self.fake.documents.clear()
        invoice.action_post()
        self.assertEqual(len(self.fake.doc_calls(kind="create")), 2)
        self.assertEqual(
            [row["state"] for row in self._registry_rows()],
            ["discarded", "finalized"],
        )

    def test_created_and_validated_in_one_step(self):
        """The app creates and validates in one savepoint: a failure after
        certifying rolls the invoice back, so the retry is a new invoice. It
        takes over the orphan document instead of issuing another one."""
        self.fake.fail(
            "PUT", r"change-state", requests.exceptions.Timeout(), apply_first=True
        )
        with self.assertRaises(UserError):
            with self.env.cr.savepoint():
                lost = self._surf_invoice()
                lost_id = lost.id
                lost.action_post()
        self.assertFalse(self.env["account.move"].browse(lost_id).exists())
        (document,) = self.fake.documents.values()
        self.assertEqual(document["status"], "final")

        retry = self._surf_invoice()
        retry.action_post()
        self.assertEqual(len(self.fake.doc_calls(kind="create")), 1)
        self.assertEqual(retry.invoicexpress_id, str(document["id"]))
        self.assertEqual(retry.name, "FT S/1")
        (row,) = self._registry_rows()
        self.assertEqual(row["move_id"], retry.id)
        self.assertIn(str(lost_id), row["note"])

    def test_orphan_with_other_content_is_left_alone(self):
        self.fake.fail(
            "PUT", r"change-state", requests.exceptions.Timeout(), apply_first=True
        )
        with self.assertRaises(UserError):
            with self.env.cr.savepoint():
                lost = self._surf_invoice()
                lost_id = lost.id
                lost.action_post()
        retry = self._surf_invoice(quantity=2)
        retry.action_post()
        self.assertEqual(len(self.fake.doc_calls(kind="create")), 2)
        orphan, linked = self._registry_rows()
        self.assertEqual((orphan["move_id"], orphan["state"]), (lost_id, "draft"))
        self.assertEqual(linked["move_id"], retry.id)
        self.assertEqual(linked["invoicexpress_id"], retry.invoicexpress_id)

    def test_link_state_of_registry_entries(self):
        """What the registry list shows (entries made in this transaction)."""
        certified = self._surf_invoice()
        certified.action_post()
        pending = self._surf_invoice()
        missing_id = self.env["account.move"].search([], order="id desc", limit=1).id
        Registry = self.env["account.invoicexpress.document"]
        values = {
            "company_id": self.company.id,
            "proprietary_uid": "uid",
            "state": "finalized",
        }
        entries = Registry.create(
            [
                dict(values, move_id=certified.id, invoicexpress_id="1"),
                dict(values, move_id=certified.id, invoicexpress_id="2"),
                dict(values, move_id=pending.id, invoicexpress_id="3"),
                dict(values, move_id=missing_id + 1000, invoicexpress_id="4"),
                dict(values, move_id=pending.id, state="discarded"),
            ]
        )
        certified.invoicexpress_id = "1"
        self.assertEqual(
            entries.mapped("link_state"),
            ["linked", "pending", "pending", "orphan", "discarded"],
        )
        self.assertEqual(entries[0].invoice_id, certified)
        for link_state, expected in (
            ("linked", entries[0]),
            ("orphan", entries[3]),
            ("discarded", entries[4]),
        ):
            found = Registry.search(
                [("id", "in", entries.ids), ("link_state", "=", link_state)]
            )
            self.assertEqual(found, expected)

    def test_duplicate_uid_in_progress(self):
        """InvoiceXpress answers 409 while another creation with the uid runs."""
        invoice = self._surf_invoice()
        self.fake.fail("POST", r"^invoices\.json$", FakeResponse(409, text=""))
        with self.assertRaisesRegex(UserError, "HTTP 409"):
            invoice.action_post()
        self.assertFalse(self._registry_rows())
