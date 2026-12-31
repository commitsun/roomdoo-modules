from datetime import timedelta
from unittest.mock import patch

import requests

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import InvoicexpressBridgeCase


@tagged("post_install", "-at_install")
class TestInvoicexpressResume(InvoicexpressBridgeCase):
    def _surf_invoice(self, quantity=1):
        return self._invoice([(self.product_surf, quantity, 45.0)])

    def _sent_uids(self):
        return [
            payload["proprietary_uid"]
            for *_, payload in self.fake.doc_calls(kind="create")
        ]

    def test_proprietary_uid_of_each_attempt(self):
        """Database and invoice, never random; every attempt has its own."""
        invoice = self._surf_invoice()
        uid = invoice._pms_ix_proprietary_uid()
        self.assertRegex(uid, r"^ODOO[0-9a-z]{1,16}\d{12}$")
        self.assertTrue(uid.endswith(f"{invoice.id:012d}"))
        self.assertEqual(uid, invoice._pms_ix_proprietary_uid())
        # Not longer than the random one of l10n_pt_account_invoicexpress.
        self.assertLessEqual(len(invoice._pms_ix_proprietary_uid(999)), 36)
        self.fake.fail("POST", r"^invoices\.json$", requests.exceptions.Timeout())
        with self.assertRaises(UserError):
            invoice.action_post()
        invoice.action_post()
        self.assertEqual(self._sent_uids(), [uid, f"{uid}R2"])
        rows = self._registry_rows()
        self.assertEqual([row["proprietary_uid"] for row in rows], [uid, f"{uid}R2"])
        self.assertEqual([row["state"] for row in rows], ["discarded", "finalized"])

    def test_lost_answer_to_the_creation(self):
        """The draft was created but its answer was lost. InvoiceXpress may
        refuse its unique id from then on: the next attempt sends another one
        and certifies the invoice. The draft left behind is no legal
        document."""
        self.fake.refuse_used_uids = True
        invoice = self._surf_invoice()
        uid = invoice._pms_ix_proprietary_uid()
        self.fake.fail(
            "POST", r"^invoices\.json$", requests.exceptions.Timeout(), apply_first=True
        )
        with self.assertRaisesRegex(UserError, "The invoice was not validated"):
            invoice.action_post()
        invoice.action_post()
        self.assertEqual(invoice.name, "FT S/1")
        left, certified = self.fake.documents.values()
        self.assertEqual(left["status"], "draft")
        self.assertEqual(invoice.invoicexpress_id, str(certified["id"]))
        self.assertEqual(self._sent_uids(), [uid, f"{uid}R2"])
        discarded, finalized = self._registry_rows()
        self.assertEqual(discarded["state"], "discarded")
        self.assertFalse(discarded["invoicexpress_id"])
        self.assertIn(f"draft with the unique id {uid}", discarded["note"])
        self.assertEqual(finalized["state"], "finalized")
        self.assertEqual(finalized["invoicexpress_id"], str(certified["id"]))

    def test_unique_id_already_used(self):
        """InvoiceXpress refuses a unique id used before (by a copy of the
        database, for instance): nothing was created, the next attempt sends
        another one."""
        self.fake.refuse_used_uids = True
        invoice = self._surf_invoice()
        uid = invoice._pms_ix_proprietary_uid()
        self.fake._create("invoice", {"invoice": {"items": []}, "proprietary_uid": uid})
        with self.assertRaisesRegex(UserError, f"its unique id {uid} was already used"):
            invoice.action_post()
        self.assertEqual(invoice.state, "draft")
        (row,) = self._registry_rows()
        self.assertEqual(row["state"], "discarded")
        invoice.action_post()
        self.assertEqual(invoice.name, "FT S/1")
        self.assertEqual(self._sent_uids(), [uid, f"{uid}R2"])

    def test_attempt_under_way_is_not_doubled(self):
        """Two validations of the same invoice at the same time (a double
        click): the second one is refused before calling InvoiceXpress. An
        attempt that died on the way is given up after a while."""
        invoice = self._surf_invoice()
        with self.env.registry.cursor() as cr:
            # Another request registered its attempt and waits for the answer.
            cr.execute(
                """
                INSERT INTO account_invoicexpress_document
                       (company_id, move_id, proprietary_uid, state,
                        create_date, write_date)
                VALUES (%s, %s, %s, 'sending', now() at time zone 'UTC',
                        now() at time zone 'UTC')
                """,
                (self.company.id, invoice.id, invoice._pms_ix_proprietary_uid()),
            )
        with self.assertRaisesRegex(UserError, "by another request right now"):
            invoice.action_post()
        self.assertFalse(self.fake.doc_calls())
        with self.env.registry.cursor() as cr:
            cr.execute(
                """
                UPDATE account_invoicexpress_document
                   SET write_date = write_date - interval '10 minutes'
                 WHERE id > %s
                """,
                (self._registry_floor,),
            )
        invoice.action_post()
        self.assertEqual(invoice.name, "FT S/1")
        self.assertEqual(len(self.fake.doc_calls(kind="create")), 1)
        self.assertTrue(self._sent_uids()[0].endswith("R2"))
        given_up, certified = self._registry_rows()
        self.assertEqual(given_up["state"], "discarded")
        self.assertEqual(certified["state"], "finalized")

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
        with self.assertRaisesRegex(UserError, "computed a total of 50.00") as caught:
            invoice.action_post()
        # It is certified: the message must not say it was not finalized.
        self.assertIn("already certified", str(caught.exception))
        self.assertNotIn("not finalized", str(caught.exception))
        self.assertEqual(len(self.fake.doc_calls(kind="create")), 1)
        self.assertEqual(invoice.state, "draft")
        self.assertEqual(document["status"], "final")

    def test_date_before_the_series_refused_by_invoicexpress(self):
        """InvoiceXpress refuses to finalize a document dated before the last
        one of its series: nothing was certified, so its draft is discarded
        at once (no alert about it), and the invoice is validated once its
        date is corrected."""
        self.fake.chronological = True
        today = fields.Date.context_today(self.env.user)
        self._surf_invoice().action_post()
        invoice = self._surf_invoice()
        invoice.invoice_date = today - timedelta(days=3)
        with self.assertRaisesRegex(UserError, "refused to certify") as caught:
            invoice.action_post()
        self.assertIn(
            "earlier than the date of the last document", str(caught.exception)
        )
        self.assertIn("Nothing was certified", str(caught.exception))
        self.assertEqual(invoice.state, "draft")
        refused = self.fake.documents[max(self.fake.documents)]
        self.assertEqual(refused["status"], "deleted")
        self.assertEqual(
            [row["state"] for row in self._registry_rows()], ["finalized", "discarded"]
        )
        invoice.invoice_date = today
        invoice.action_post()
        self.assertEqual(invoice.name, "FT S/2")
        self.assertEqual(len(self.fake.doc_calls(kind="create")), 3)
        self.assertEqual(
            [row["state"] for row in self._registry_rows()],
            ["finalized", "discarded", "finalized"],
        )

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
        pending = self._surf_invoice()
        missing_id = self.env["account.move"].search([], order="id desc", limit=1).id
        sending = self._surf_invoice()
        Registry = self.env["account.invoicexpress.document"]
        values = {
            "company_id": self.company.id,
            "proprietary_uid": "uid",
            "state": "finalized",
        }
        entries = Registry.create(
            [
                dict(values, move_id=certified.id, invoicexpress_id="1"),
                dict(values, move_id=sending.id, state="sending"),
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
            ("pending", entries[1:3]),
            ("orphan", entries[3]),
            ("discarded", entries[4]),
        ):
            found = Registry.search(
                [("id", "in", entries.ids), ("link_state", "=", link_state)]
            )
            self.assertEqual(found, expected)
