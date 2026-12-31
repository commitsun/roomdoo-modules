from datetime import timedelta

import requests

from odoo import SUPERUSER_ID, Command, api, fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import InvoicexpressBridgeCase


@tagged("post_install", "-at_install")
class TestInvoicexpressOrphans(InvoicexpressBridgeCase):
    """Documents whose invoice failed after they were certified."""

    def _surf_invoice(self, invoice_date=None):
        return self._invoice([(self.product_surf, 1, 45.0)], invoice_date=invoice_date)

    def _today(self):
        return fields.Date.context_today(self.env.user)

    def _certify_then_fail(self):
        """Certified, then a later step of the same request fails (another
        invoice of the folio, the replacement of an edited invoice...): the
        invoice is rolled back and its document stays certified."""
        with self.assertRaisesRegex(UserError, "Later step failed"):
            with self.env.cr.savepoint():
                lost = self._surf_invoice()
                lost.action_post()
                raise UserError("Later step failed")
        (document,) = self.fake.documents.values()
        self.assertEqual(document["status"], "final")
        return document

    def _run_alert_cron(self):
        """The cron sees what other transactions committed, as in production."""
        with self.env.registry.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            env["account.invoicexpress.document"]._cron_alert_unlinked()

    def _activities(self):
        with self.env.registry.cursor() as cr:
            cr.execute(
                """
                SELECT res_id, user_id FROM mail_activity
                 WHERE res_model = 'account.invoicexpress.document'
                   AND res_id > %s
                """,
                (self._registry_floor,),
            )
            return cr.fetchall()

    def _age_registry(self, minutes):
        with self.env.registry.cursor() as cr:
            cr.execute(
                """
                UPDATE account_invoicexpress_document
                   SET write_date = write_date - %s * interval '1 minute'
                 WHERE id > %s
                """,
                (minutes, self._registry_floor),
            )

    def test_lost_invoice_issued_again_another_day(self):
        """The same sale invoiced again the next day is not certified twice."""
        document = self._certify_then_fail()
        retry = self._surf_invoice(invoice_date=self._today() + timedelta(days=1))
        with self.assertRaisesRegex(
            UserError, "already certified document S/1"
        ) as caught:
            retry.action_post()
        self.assertIn("no longer exists in Odoo", str(caught.exception))
        self.assertEqual(len(self.fake.doc_calls(kind="create")), 1)
        self.assertEqual(retry.state, "draft")
        # It is the same sale: dated as its document, the invoice gets it.
        retry.invoice_date = self._today()
        retry.action_post()
        self.assertEqual(retry.invoicexpress_id, str(document["id"]))
        self.assertEqual(retry.name, "FT S/1")
        self.assertEqual(len(self.fake.doc_calls(kind="create")), 1)

    def test_lost_invoice_whose_document_was_cancelled(self):
        document = self._certify_then_fail()
        document["status"] = "canceled"
        retry = self._surf_invoice(invoice_date=self._today() + timedelta(days=1))
        retry.action_post()
        self.assertEqual(len(self.fake.doc_calls(kind="create")), 2)
        self.assertNotEqual(retry.invoicexpress_id, str(document["id"]))
        cancelled, certified = self._registry_rows()
        self.assertEqual(cancelled["state"], "discarded")
        self.assertIn("canceled", cancelled["note"])
        self.assertEqual(certified["state"], "finalized")

    def test_invoice_left_in_draft_with_its_document(self):
        """The answer of the certification was lost and the invoice stayed in
        draft: the same sale is validated from that invoice, not another."""
        first = self._surf_invoice()
        self.fake.fail(
            "PUT", r"change-state", requests.exceptions.Timeout(), apply_first=True
        )
        with self.assertRaises(UserError):
            first.action_post()
        second = self._surf_invoice(invoice_date=self._today() + timedelta(days=1))
        with self.assertRaisesRegex(
            UserError, "validate .* again instead of this invoice"
        ) as caught:
            second.action_post()
        self.assertIn(first.display_name, str(caught.exception))
        self.assertEqual(len(self.fake.doc_calls(kind="create")), 1)
        first.action_post()
        self.assertEqual(first.name, "FT S/1")
        # A sale of the same product to the same customer, another day.
        second.action_post()
        self.assertEqual(second.name, "FT S/2")
        self.assertEqual(len(self.fake.doc_calls(kind="create")), 2)

    def test_same_content_another_day_is_another_sale(self):
        first = self._surf_invoice()
        first.action_post()
        second = self._surf_invoice(invoice_date=self._today() + timedelta(days=1))
        second.action_post()
        self.assertEqual((first.name, second.name), ("FT S/1", "FT S/2"))

    def test_accounting_is_told_about_documents_without_invoice(self):
        document = self._certify_then_fail()
        (row,) = self._registry_rows()
        admin = self.env.ref("base.user_admin")
        self._run_alert_cron()
        self.assertFalse(self._activities(), "Not before 15 minutes")
        self._age_registry(20)
        self._run_alert_cron()
        activities = self._activities()
        self.assertIn((row["id"], admin.id), activities)
        self._run_alert_cron()
        self.assertEqual(self._activities(), activities, "Told only once")
        # Accounting cancels the document in InvoiceXpress; the next
        # validation of that sale discards it and the alert is closed.
        document["status"] = "canceled"
        retry = self._surf_invoice(invoice_date=self._today() + timedelta(days=1))
        retry.action_post()
        self._run_alert_cron()
        self.assertFalse(self._activities())

    def test_administrators_told_without_accounting_managers(self):
        """Without accounting managers in the company, its administrators
        get the alert, and they can open the document it is about."""
        self._certify_then_fail()
        (row,) = self._registry_rows()
        self._age_registry(20)
        with self.env.registry.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            admin = env.ref("base.user_admin")
            env.ref("account.group_account_manager").users = [Command.clear()]
            self.assertTrue(admin.has_group("base.group_system"))
            self.assertFalse(admin.has_group("account.group_account_manager"))
            env["account.invoicexpress.document"]._cron_alert_unlinked()
            env.cr.execute(
                """
                SELECT user_id FROM mail_activity
                 WHERE res_model = 'account.invoicexpress.document' AND res_id = %s
                """,
                (row["id"],),
            )
            users = [user_id for (user_id,) in env.cr.fetchall()]
            Registry = env["account.invoicexpress.document"].with_user(admin)
            state = Registry.browse(row["id"]).read(["state"])[0]["state"]
            # Nothing of this test stays in the database.
            cr.rollback()
        self.assertIn(admin.id, users)
        self.assertEqual(state, "finalized")
