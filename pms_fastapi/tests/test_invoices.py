from unittest.mock import patch

from fastapi import status
from fastapi.responses import Response

from odoo import Command
from odoo.tests import tagged

from odoo.addons.pms_fastapi.tests.common import CommonTestPmsApi


@tagged("post_install", "-at_install")
class TestInvoicesEndpoints(CommonTestPmsApi):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        company = cls.test_company
        if not company.chart_template_id:
            coa = cls.env.ref("l10n_generic_coa.configurable_chart_template", False)
            if not coa:
                coa = cls.env["account.chart.template"].search(
                    [("visible", "=", True)], limit=1
                )
            if not coa:
                cls.skipTest(cls, "No chart of accounts available.")
            coa.try_loading(company=company, install_demo=False)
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
        cls.journal_misc = cls.env["account.journal"].search(
            [("type", "=", "general"), ("company_id", "=", company.id)], limit=1
        )
        cls.receivable_account = cls.env["account.account"].search(
            [
                ("account_type", "=", "asset_receivable"),
                ("company_id", "=", company.id),
            ],
            limit=1,
        )
        cls.revenue_account = cls.env["account.account"].search(
            [("account_type", "=", "income"), ("company_id", "=", company.id)],
            limit=1,
        )
        cls.partner = cls.env["res.partner"].create({"name": "Test Invoice Partner"})

    def _create_invoice(self, move_type="out_invoice", amount=100.0, pms_property=None):
        invoice = self.env["account.move"].create(
            {
                "move_type": move_type,
                "partner_id": self.partner.id,
                "pms_property_id": (pms_property or self.test_property).id,
                "journal_id": self.journal_sale.id,
                "invoice_line_ids": [
                    Command.create(
                        {
                            "name": "Test line",
                            "quantity": 1,
                            "price_unit": amount,
                            "tax_ids": [Command.clear()],
                        }
                    )
                ],
            }
        )
        invoice.action_post()
        return invoice

    def _find_item(self, response, move_id):
        return next(i for i in response.json()["items"] if i["id"] == move_id)

    def _reconcile_moves(self, *moves):
        lines = self.env["account.move.line"]
        for move in moves:
            lines |= move.line_ids.filtered(
                lambda line: line.account_type == "asset_receivable"
            )
        lines.reconcile()

    def _create_draft_invoice(self, amount=100.0):
        return self.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": self.partner.id,
                "pms_property_id": self.test_property.id,
                "journal_id": self.journal_sale.id,
                "invoice_line_ids": [
                    Command.create(
                        {
                            "name": "Test line",
                            "quantity": 1,
                            "price_unit": amount,
                            "tax_ids": [Command.clear()],
                        }
                    )
                ],
            }
        )

    def test_validate_invoice(self):
        """POST /invoices/{id}/validate validates a draft invoice."""
        invoice = self._create_draft_invoice()
        self.assertEqual(invoice.state, "draft")
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.post(f"/invoices/{invoice.id}/validate")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        data = response.json()
        self.assertEqual(data["state"], "posted")
        self.assertEqual(data["id"], invoice.id)

    def test_validate_invoice_already_posted(self):
        """POST /invoices/{id}/validate returns 400 for an already posted invoice."""
        invoice = self._create_invoice()
        self.assertEqual(invoice.state, "posted")
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.post(f"/invoices/{invoice.id}/validate")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        data = response.json()
        self.assertEqual(data["type"], "/errors/invoice-not-draft")

    def test_validate_invoice_not_found(self):
        """POST /invoices/{id}/validate returns 404 for a non-existent invoice."""
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.post("/invoices/999999999/validate")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_delete_invoice(self):
        """DELETE /invoices/{id} removes a draft invoice and returns 204."""
        invoice = self._create_draft_invoice()
        self.assertEqual(invoice.state, "draft")
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.delete(f"/invoices/{invoice.id}")
        self.assertEqual(
            response.status_code, status.HTTP_204_NO_CONTENT, response.text
        )
        self.assertFalse(invoice.exists())

    def test_delete_invoice_posted_requires_confirmation(self):
        """DELETE /invoices/{id} on a posted invoice without confirmRefund -> 409."""
        invoice = self._create_invoice()
        self.assertEqual(invoice.state, "posted")
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.delete(f"/invoices/{invoice.id}")
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT, response.text)
        self.assertEqual(
            response.json()["type"], "/errors/invoice-refund-confirmation-required"
        )
        self.assertTrue(invoice.exists())
        self.assertEqual(invoice.state, "posted")

    def test_delete_invoice_posted_with_confirm_refund(self):
        """DELETE with confirmRefund=true reverses the posted invoice and returns
        the credit note that cancels it.

        The reversal fully reconciles against the original (cancel=True), so the
        invoice stays posted but its payment_state becomes 'reversed'.
        """
        invoice = self._create_invoice(amount=100.0)
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.delete(f"/invoices/{invoice.id}?confirmRefund=true")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        data = response.json()
        self.assertNotEqual(data["id"], invoice.id)
        credit_note = self.env["account.move"].browse(data["id"])
        self.assertEqual(credit_note.move_type, "out_refund")
        invoice.invalidate_recordset(["payment_state"])
        self.assertEqual(invoice.payment_state, "reversed")

    def test_delete_invoice_posted_reason_recorded(self):
        """DELETE with confirmRefund=true records the reason on the credit note ref."""
        invoice = self._create_invoice(amount=100.0)
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.delete(
                f"/invoices/{invoice.id}?confirmRefund=true&reason=Wrong+customer"
            )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        credit_note = self.env["account.move"].browse(response.json()["id"])
        self.assertIn("Wrong customer", credit_note.ref)

    def test_delete_invoice_paid_keeps_payments(self):
        """DELETE with confirmRefund=true on a paid invoice posts an open credit
        note and leaves the original paid (not reconciled against it)."""
        invoice = self._create_invoice(amount=100.0)
        self.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=invoice.ids
        ).create({})._create_payments()
        invoice.invalidate_recordset(["payment_state"])
        self.assertEqual(invoice.payment_state, "paid")
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.delete(f"/invoices/{invoice.id}?confirmRefund=true")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        credit_note = self.env["account.move"].browse(response.json()["id"])
        self.assertEqual(credit_note.move_type, "out_refund")
        self.assertEqual(credit_note.state, "posted")
        # Credit note is open (refund owed), not reconciled against the original.
        self.assertEqual(credit_note.payment_state, "not_paid")
        # Original keeps its payment untouched.
        invoice.invalidate_recordset(["payment_state"])
        self.assertEqual(invoice.payment_state, "paid")

    def test_delete_invoice_cancelled(self):
        """DELETE on an already cancelled invoice returns 409 and keeps it."""
        invoice = self._create_invoice()
        invoice.button_cancel()
        self.assertEqual(invoice.state, "cancel")
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.delete(f"/invoices/{invoice.id}?confirmRefund=true")
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT, response.text)
        self.assertEqual(response.json()["type"], "/errors/invoice-not-deletable")
        self.assertTrue(invoice.exists())

    def test_delete_invoice_not_found(self):
        """DELETE /invoices/{id} returns 404 for a non-existent invoice."""
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.delete("/invoices/999999999")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_invoices_get(self):
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.get("/invoices")
            self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
            self.assertIn("count", response.json())
            self.assertIn("items", response.json())

    def test_get_invoice_detail(self):
        """GET /invoices/{id} returns the InvoiceDetail of a single invoice."""
        invoice = self._create_invoice(amount=120.0)
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.get(f"/invoices/{invoice.id}")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        data = response.json()
        self.assertEqual(data["id"], invoice.id)
        self.assertEqual(data["state"], "posted")
        # InvoiceDetail-only fields absent from InvoiceSummary.
        self.assertIn("lines", data)
        self.assertIn("payments", data)

    def test_get_invoice_detail_not_found(self):
        """GET /invoices/{id} returns 404 (ProblemDetail) for a missing invoice."""
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.get("/invoices/999999999")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND, response.text)
        self.assertEqual(response.json()["type"], "/errors/not-found")

    def test_invoice_payment_type_payment(self):
        """Register a payment against an invoice and check paymentType=payment."""
        invoice = self._create_invoice(amount=150.0)
        payment = (
            self.env["account.payment.register"]
            .with_context(active_model="account.move", active_ids=invoice.ids)
            .create({})
            ._create_payments()
        )
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.get(f"/invoices?name={invoice.name}")
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            items = response.json()["items"]
            self.assertEqual(len(items), 1)
            inv_data = items[0]
            self.assertEqual(inv_data["paymentState"], "paid")
            self.assertEqual(len(inv_data["payments"]), 1)

            pay = inv_data["payments"][0]
            self.assertEqual(pay["paymentType"], "payment")
            self.assertEqual(pay["amount"], 150.0)
            self.assertEqual(pay["ref"], payment.move_id.name)
            self.assertEqual(pay["paymentDate"], str(payment.date))
            self.assertIsNotNone(pay["paymentMethod"])
            self.assertEqual(pay["journal"]["id"], payment.journal_id.id)

    def test_invoice_payment_type_refund(self):
        """Reconcile an invoice with a credit note and check paymentType=refund."""
        invoice = self._create_invoice(amount=200.0)
        refund = self._create_invoice(move_type="out_refund", amount=200.0)
        self._reconcile_moves(invoice, refund)

        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.get(f"/invoices?name={invoice.name}")
            inv_data = self._find_item(response, invoice.id)
            self.assertIn(inv_data["paymentState"], ("paid", "reversed"))
            self.assertEqual(len(inv_data["payments"]), 1)

            pay = inv_data["payments"][0]
            self.assertEqual(pay["paymentType"], "refund")
            self.assertEqual(pay["amount"], 200.0)
            self.assertEqual(pay["ref"], refund.name)
            self.assertEqual(pay["paymentDate"], str(refund.date))
            self.assertIsNone(pay["paymentMethod"])
            self.assertEqual(pay["journal"]["id"], refund.journal_id.id)

    def test_invoice_payment_type_entry(self):
        """Reconcile an invoice with a journal entry and check paymentType=entry."""
        invoice = self._create_invoice(amount=80.0)
        entry = self.env["account.move"].create(
            {
                "move_type": "entry",
                "journal_id": self.journal_misc.id,
                "line_ids": [
                    Command.create(
                        {
                            "account_id": self.receivable_account.id,
                            "partner_id": self.partner.id,
                            "credit": 80.0,
                        }
                    ),
                    Command.create(
                        {
                            "account_id": self.revenue_account.id,
                            "debit": 80.0,
                        }
                    ),
                ],
            }
        )
        entry.action_post()
        self._reconcile_moves(invoice, entry)

        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.get(f"/invoices?name={invoice.name}")
            inv_data = self._find_item(response, invoice.id)
            self.assertEqual(inv_data["paymentState"], "paid")
            self.assertEqual(len(inv_data["payments"]), 1)

            pay = inv_data["payments"][0]
            self.assertEqual(pay["paymentType"], "entry")
            self.assertEqual(pay["amount"], 80.0)
            self.assertEqual(pay["ref"], entry.name)
            self.assertEqual(pay["paymentDate"], str(entry.date))
            self.assertIsNone(pay["paymentMethod"])
            self.assertEqual(pay["journal"]["id"], entry.journal_id.id)

    def test_invoice_payment_type_invoice(self):
        """Reconcile a refund with an invoice and check paymentType=invoice
        from the refund's perspective."""
        invoice = self._create_invoice(amount=120.0)
        refund = self._create_invoice(move_type="out_refund", amount=120.0)
        self._reconcile_moves(invoice, refund)

        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.get(f"/invoices?name={refund.name}")
            inv_data = self._find_item(response, refund.id)
            self.assertEqual(len(inv_data["payments"]), 1)

            pay = inv_data["payments"][0]
            self.assertEqual(pay["paymentType"], "invoice")
            self.assertEqual(pay["amount"], 120.0)
            self.assertEqual(pay["ref"], invoice.name)
            self.assertEqual(pay["paymentDate"], str(invoice.date))

    def test_invoice_share_url_posted(self):
        """GET /invoices/{id}/share returns portal URL for a posted invoice."""
        invoice = self._create_invoice()
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.get(f"/invoices/{invoice.id}/share")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        data = response.json()
        self.assertIn("url", data)
        self.assertIn("access_token=", data["url"])
        self.assertIn("/my/invoices/", data["url"])

    def test_invoice_share_url_draft(self):
        """GET /invoices/{id}/share returns proforma portal URL for a draft invoice."""
        invoice = self.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": self.partner.id,
                "pms_property_id": self.test_property.id,
                "journal_id": self.journal_sale.id,
                "invoice_line_ids": [
                    Command.create(
                        {
                            "name": "Draft line",
                            "quantity": 1,
                            "price_unit": 50.0,
                            "tax_ids": [Command.clear()],
                        }
                    )
                ],
            }
        )
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.get(f"/invoices/{invoice.id}/share")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        data = response.json()
        self.assertIn("url", data)
        self.assertIn("access_token=", data["url"])
        self.assertIn("proforma", data["url"])

    def test_invoice_share_url_not_found(self):
        """GET /invoices/{id}/share returns 404 for a non-existent invoice."""
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.get("/invoices/999999999/share")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_invoice_report_pdf(self):
        """GET /invoices/{id}/report returns PDF for a posted invoice."""
        invoice = self._create_invoice()
        fake_pdf = b"%PDF-1.4 fake"
        with patch(
            "odoo.addons.base.models.ir_actions_report.IrActionsReport"
            "._render_qweb_pdf",
            return_value=(fake_pdf, "pdf"),
        ):
            with self._create_test_client() as test_client:
                self._login(test_client)
                response = test_client.get(f"/invoices/{invoice.id}/report")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertEqual(response.headers["content-type"], "application/pdf")
        self.assertIn("attachment", response.headers["content-disposition"])
        self.assertIn(".pdf", response.headers["content-disposition"])
        self.assertEqual(response.content, fake_pdf)

    def test_invoice_report_pdf_not_found(self):
        """GET /invoices/{id}/report returns 404 for a non-existent invoice."""
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.get("/invoices/999999999/report")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_invoice_mixed_reconciliation(self):
        """Invoice partially paid with a payment and partially with a refund."""
        invoice = self._create_invoice(amount=300.0)

        # Partial payment of 200
        self.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=invoice.ids
        ).create({"amount": 200.0})._create_payments()

        # Refund for remaining 100
        refund = self._create_invoice(move_type="out_refund", amount=100.0)
        self._reconcile_moves(invoice, refund)

        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.get(f"/invoices?name={invoice.name}")
            inv_data = self._find_item(response, invoice.id)
            self.assertEqual(inv_data["paymentState"], "paid")
            self.assertEqual(len(inv_data["payments"]), 2)

            payments_by_type = {p["paymentType"]: p for p in inv_data["payments"]}
            self.assertIn("payment", payments_by_type)
            self.assertIn("refund", payments_by_type)
            self.assertEqual(payments_by_type["payment"]["amount"], 200.0)
            self.assertEqual(payments_by_type["refund"]["amount"], 100.0)
            self.assertEqual(payments_by_type["refund"]["ref"], refund.name)

    # ---------------------------------------------------------------
    # Property scope of reports and listing: the test user only has
    # access to test_property; the other property is of the same company.
    # ---------------------------------------------------------------
    def _create_other_property_invoice(self):
        other_property = self.env["pms.property"].create(
            {
                "name": "Property 2",
                "company_id": self.test_company.id,
                "default_pricelist_id": self.test_pricelist.id,
            }
        )
        return other_property, self._create_invoice(pms_property=other_property)

    def _patch_invoices_pdf(self):
        return patch(
            "odoo.addons.base.models.ir_actions_report.IrActionsReport"
            "._render_qweb_pdf",
            return_value=(b"%PDF-1.4 fake", "pdf"),
        )

    def _patch_accounting_report(self):
        helper_class = type(self.env["pms_api_invoice.invoice_router.helper"])
        return patch.object(
            helper_class,
            "_render_invoice_xlsx",
            return_value=Response(content=b"xlsx"),
        )

    def test_invoices_report_ids_of_another_property_are_refused(self):
        invoice = self._create_invoice()
        _other_property, other_invoice = self._create_other_property_invoice()
        with self._patch_invoices_pdf() as render:
            with self._create_test_client(raise_server_exceptions=False) as test_client:
                self._login(test_client)
                response = test_client.post(
                    f"/invoices/report?ids={invoice.id}&ids={other_invoice.id}"
                )
                self.assertEqual(
                    response.status_code, status.HTTP_403_FORBIDDEN, response.text
                )
                self.assertEqual(response.json(), {"detail": "AccessError"})
                render.assert_not_called()
                response = test_client.post(f"/invoices/report?ids={invoice.id}")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertEqual(response.headers["content-type"], "application/pdf")

    def test_invoices_report_filters_of_another_property_are_refused(self):
        self._create_invoice()
        other_property, _other_invoice = self._create_other_property_invoice()
        with self._patch_invoices_pdf() as render:
            with self._create_test_client(raise_server_exceptions=False) as test_client:
                self._login(test_client)
                response = test_client.post(
                    f"/invoices/report?pmsPropertyId={other_property.id}"
                )
                self.assertEqual(
                    response.status_code, status.HTTP_403_FORBIDDEN, response.text
                )
                render.assert_not_called()
                response = test_client.post(
                    f"/invoices/report?pmsPropertyId={self.test_property.id}"
                )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)

    def test_accounting_report_ids_of_another_property_are_refused(self):
        invoice = self._create_invoice()
        _other_property, other_invoice = self._create_other_property_invoice()
        with self._patch_accounting_report() as render:
            with self._create_test_client(raise_server_exceptions=False) as test_client:
                self._login(test_client)
                response = test_client.post(
                    f"/invoices/accounting-report?format=xlsx&ids={invoice.id}"
                    f"&ids={other_invoice.id}"
                )
                self.assertEqual(
                    response.status_code, status.HTTP_403_FORBIDDEN, response.text
                )
                render.assert_not_called()
                response = test_client.post(
                    f"/invoices/accounting-report?format=xlsx&ids={invoice.id}"
                )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertEqual(render.call_args[0][0], invoice)

    def test_accounting_report_filters_of_another_property_are_refused(self):
        invoice = self._create_invoice()
        other_property, other_invoice = self._create_other_property_invoice()
        with self._patch_accounting_report() as render:
            with self._create_test_client(raise_server_exceptions=False) as test_client:
                self._login(test_client)
                response = test_client.post(
                    "/invoices/accounting-report?format=xlsx"
                    f"&pmsPropertyId={other_property.id}"
                )
                self.assertEqual(
                    response.status_code, status.HTTP_403_FORBIDDEN, response.text
                )
                render.assert_not_called()
                response = test_client.post(
                    "/invoices/accounting-report?format=xlsx"
                    f"&pmsPropertyId={self.test_property.id}"
                )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        exported = render.call_args[0][0]
        self.assertIn(invoice, exported)
        self.assertNotIn(other_invoice, exported)

    def test_accounting_report_scope_is_the_user_properties_and_companies(self):
        helper = (
            self.env["pms_api_invoice.invoice_router.helper"]
            .with_user(self.test_user)
            .new()
        )
        self.assertEqual(
            helper._get_accounting_report_scope_domain(),
            [
                ("company_id", "in", self.test_user.company_ids.ids),
                "|",
                ("pms_property_id", "=", False),
                ("pms_property_id", "in", [self.test_property.id]),
            ],
        )

    def test_invoice_list_of_another_property_is_refused_on_empty_page(self):
        self._create_invoice()
        other_property, _other_invoice = self._create_other_property_invoice()
        with self._create_test_client(raise_server_exceptions=False) as test_client:
            self._login(test_client)
            response = test_client.get(
                f"/invoices?pmsPropertyId={other_property.id}&page=1000"
            )
            self.assertEqual(
                response.status_code, status.HTTP_403_FORBIDDEN, response.text
            )
            response = test_client.get(
                f"/invoices?pmsPropertyId={self.test_property.id}&page=1000"
            )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertGreaterEqual(response.json()["count"], 1)
        self.assertEqual(response.json()["items"], [])
