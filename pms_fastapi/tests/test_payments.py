from datetime import date
from unittest.mock import patch

from fastapi import status
from fastapi.responses import Response

from odoo import Command
from odoo.exceptions import AccessDenied
from odoo.tests import tagged

from odoo.addons.pms_fastapi.tests.common import CommonTestPmsApiPayment


@tagged("post_install", "-at_install")
class TestPaymentsLedgerEndpoints(CommonTestPmsApiPayment):
    """The cross-type payments ledger: listing, single read, report, cancel.

    Creation and edition are per-entity and live in test_customer_payments,
    test_supplier_payments and test_internal_transfers.
    """

    def _items_by_id(self, response):
        return {item["id"]: item for item in response.json()["items"]}

    def test_list_payments_shape_and_mapping(self):
        """GET /payments returns count+items and maps a customer payment."""
        payment = self._create_payment(amount=120.0, ref="206/26/026544")
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.get(
                f"/payments?pmsPropertyId={self.test_property.id}"
            )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        body = response.json()
        self.assertIn("count", body)
        self.assertIn("items", body)
        item = self._items_by_id(response)[payment.id]
        self.assertEqual(item["paymentType"], "customerPayment")
        self.assertEqual(item["amount"], 120.0)
        self.assertEqual(item["reference"], "206/26/026544")
        self.assertEqual(item["partner"]["id"], self.customer.id)
        self.assertIsNotNone(item["currency"]["code"])
        self.assertIsNotNone(item["createdBy"]["id"])
        self.assertIsNotNone(item["paymentMethod"]["id"])

    def test_amount_always_positive(self):
        """Outbound payments are reported with a positive (absolute) amount."""
        refund = self._create_payment(
            amount=50.0, payment_type="outbound", partner_type="customer"
        )
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.get(
                f"/payments?pmsPropertyId={self.test_property.id}"
            )
        item = self._items_by_id(response)[refund.id]
        self.assertEqual(item["paymentType"], "customerRefund")
        self.assertEqual(item["amount"], 50.0)

    def test_payment_type_filter(self):
        """paymentType filters by transaction type."""
        customer_pay = self._create_payment(
            payment_type="inbound", partner_type="customer"
        )
        supplier_pay = self._create_payment(
            payment_type="outbound", partner_type="supplier", partner=self.supplier
        )
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.get(
                f"/payments?pmsPropertyId={self.test_property.id}"
                "&paymentType=customerPayment"
            )
        items = self._items_by_id(response)
        self.assertIn(customer_pay.id, items)
        self.assertNotIn(supplier_pay.id, items)

    def test_amount_filters(self):
        """amountGt / amountLt / amountEq filter by absolute amount."""
        low = self._create_payment(amount=10.0)
        high = self._create_payment(amount=1000.0)
        with self._create_test_client() as test_client:
            self._login(test_client)
            gt = self._items_by_id(
                test_client.get(
                    f"/payments?pmsPropertyId={self.test_property.id}&amountGt=100"
                )
            )
            eq = self._items_by_id(
                test_client.get(
                    f"/payments?pmsPropertyId={self.test_property.id}&amountEq=10"
                )
            )
        self.assertIn(high.id, gt)
        self.assertNotIn(low.id, gt)
        self.assertIn(low.id, eq)
        self.assertNotIn(high.id, eq)

    def test_reference_filter(self):
        """reference filters exclusively on the payment reference."""
        match = self._create_payment(ref="UNIQUEREF123")
        other = self._create_payment(ref="somethingelse")
        with self._create_test_client() as test_client:
            self._login(test_client)
            items = self._items_by_id(
                test_client.get(
                    f"/payments?pmsPropertyId={self.test_property.id}"
                    "&reference=UNIQUEREF123"
                )
            )
        self.assertIn(match.id, items)
        self.assertNotIn(other.id, items)

    def _payment_with_payment_reference(self, payment_reference, ref=""):
        payment = self._create_payment(ref=ref, post=False)
        payment.payment_reference = payment_reference
        payment.action_post()
        return payment

    def test_payment_reference_output_and_search(self):
        """paymentReference is exposed, and both the reference filter and the
        global search also match it."""
        match = self._payment_with_payment_reference("TPV-UNIQUE-77", ref="R1")
        other = self._create_payment(ref="somethingelse")
        base = f"/payments?pmsPropertyId={self.test_property.id}"
        with self._create_test_client() as test_client:
            self._login(test_client)
            listed = self._items_by_id(test_client.get(base))
            by_reference = self._items_by_id(
                test_client.get(f"{base}&reference=TPV-UNIQUE-77")
            )
            by_global = self._items_by_id(
                test_client.get(f"{base}&globalSearch=TPV-UNIQUE-77")
            )
            detail = test_client.get(f"/payments/{match.id}").json()
        self.assertEqual(listed[match.id]["paymentReference"], "TPV-UNIQUE-77")
        self.assertEqual(listed[match.id]["reference"], "R1")
        self.assertEqual(listed[other.id]["paymentReference"], "")
        self.assertEqual(detail["paymentReference"], "TPV-UNIQUE-77")
        self.assertIn(match.id, by_reference)
        self.assertNotIn(other.id, by_reference)
        self.assertIn(match.id, by_global)
        self.assertNotIn(other.id, by_global)

    def test_invalid_date_range_returns_422(self):
        """dateTo earlier than dateFrom is rejected with 422."""
        with self._create_test_client(raise_server_exceptions=False) as test_client:
            self._login(test_client)
            response = test_client.get(
                f"/payments?pmsPropertyId={self.test_property.id}"
                "&dateFrom=2025-12-31&dateTo=2025-01-01"
            )
        self.assertEqual(
            response.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, response.text
        )

    def test_property_journal_scope(self):
        """Payments on journals not tied to the property are out of scope."""
        in_scope = self._create_payment(journal=self.journal_bank)
        out_scope = self._create_payment(journal=self.journal_no_property)
        with self._create_test_client() as test_client:
            self._login(test_client)
            items = self._items_by_id(
                test_client.get(f"/payments?pmsPropertyId={self.test_property.id}")
            )
        self.assertIn(in_scope.id, items)
        self.assertNotIn(out_scope.id, items)

    def test_internal_transfer_both_legs(self):
        """Internal transfers return BOTH legs (inbound + outbound), each as
        internalTransfer, replicating the legacy API (no dedup)."""
        outbound = self._create_payment(
            amount=30000.0,
            payment_type="outbound",
            is_internal_transfer=True,
            destination_journal=self.journal_bank2,
        )
        inbound = self._create_payment(
            amount=30000.0,
            payment_type="inbound",
            is_internal_transfer=True,
            journal=self.journal_bank2,
            destination_journal=self.journal_bank,
        )
        with self._create_test_client() as test_client:
            self._login(test_client)
            items = self._items_by_id(
                test_client.get(f"/payments?pmsPropertyId={self.test_property.id}")
            )
        self.assertIn(outbound.id, items)
        self.assertIn(inbound.id, items)
        self.assertEqual(items[outbound.id]["paymentType"], "internalTransfer")
        self.assertEqual(items[inbound.id]["paymentType"], "internalTransfer")
        # Both legs carry a positive amount (contract); they are told apart by
        # their payment method, not by sign.
        self.assertEqual(items[outbound.id]["amount"], 30000.0)
        self.assertEqual(items[inbound.id]["amount"], 30000.0)

    def test_get_payment_by_id(self):
        """GET /payments/{id} returns the single payment, any type, so that the
        front can tell which entity holds its full representation."""
        payment = self._create_payment(amount=120.0, ref="206/26/026735")
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.get(f"/payments/{payment.id}")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        body = response.json()
        self.assertEqual(body["id"], payment.id)
        self.assertEqual(body["paymentType"], "customerPayment")
        self.assertEqual(body["amount"], 120.0)
        self.assertEqual(body["reference"], "206/26/026735")
        self.assertEqual(body["partner"]["id"], self.customer.id)
        self.assertIsNotNone(body["currency"]["code"])

    def test_get_payment_by_id_accepts_any_type(self):
        """The ledger addresses payments of any type, unlike the entities."""
        transfer = self._create_payment(
            amount=500.0,
            payment_type="outbound",
            is_internal_transfer=True,
            destination_journal=self.journal_bank2,
        )
        supplier_pay = self._create_payment(
            amount=80.0,
            payment_type="outbound",
            partner_type="supplier",
            partner=self.supplier,
        )
        with self._create_test_client() as test_client:
            self._login(test_client)
            transfer_body = test_client.get(f"/payments/{transfer.id}").json()
            supplier_body = test_client.get(f"/payments/{supplier_pay.id}").json()
        self.assertEqual(transfer_body["paymentType"], "internalTransfer")
        self.assertEqual(supplier_body["paymentType"], "supplierPayment")

    def test_get_unknown_payment_returns_404(self):
        """GET /payments/{id} on a missing id returns 404 payment-not-found."""
        with self._create_test_client(raise_server_exceptions=False) as test_client:
            self._login(test_client)
            response = test_client.get("/payments/999999")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND, response.text)
        self.assertEqual(response.json()["type"], "/errors/payment-not-found")

    def test_payment_report_pdf(self):
        """GET /payments/{id}/report returns the PDF for a posted payment."""
        payment = self._create_payment(amount=120.0)
        fake_pdf = b"%PDF-1.4 fake"
        with patch(
            "odoo.addons.base.models.ir_actions_report.IrActionsReport"
            "._render_qweb_pdf",
            return_value=(fake_pdf, "pdf"),
        ):
            with self._create_test_client() as test_client:
                self._login(test_client)
                response = test_client.get(f"/payments/{payment.id}/report")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertEqual(response.headers["content-type"], "application/pdf")
        self.assertIn("attachment", response.headers["content-disposition"])
        self.assertIn(".pdf", response.headers["content-disposition"])
        self.assertEqual(response.content, fake_pdf)

    def test_payment_report_pdf_not_found(self):
        """GET /payments/{id}/report on a missing id returns 404."""
        with self._create_test_client(raise_server_exceptions=False) as test_client:
            self._login(test_client)
            response = test_client.get("/payments/999999/report")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND, response.text)
        self.assertEqual(response.json()["type"], "/errors/payment-not-found")

    def test_cancel_payment(self):
        """POST /payments/{id}/cancel cancels the payment and returns it."""
        payment = self._create_payment(amount=150.0)
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.post(f"/payments/{payment.id}/cancel")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertEqual(response.json()["id"], payment.id)
        self.assertEqual(payment.state, "cancel")

    def test_cancel_payment_drops_it_from_listing(self):
        """A cancelled payment leaves the (posted-only) listing."""
        payment = self._create_payment(amount=150.0)
        with self._create_test_client() as test_client:
            self._login(test_client)
            test_client.post(f"/payments/{payment.id}/cancel")
            items = self._items_by_id(
                test_client.get(f"/payments?pmsPropertyId={self.test_property.id}")
            )
        self.assertNotIn(payment.id, items)

    def test_cancelled_payment_is_still_readable(self):
        """Cancelling removes the payment from the listing but not from the
        ledger read: item resolution does not filter by state."""
        payment = self._create_payment(amount=150.0)
        with self._create_test_client() as test_client:
            self._login(test_client)
            test_client.post(f"/payments/{payment.id}/cancel")
            response = test_client.get(f"/payments/{payment.id}")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertEqual(response.json()["id"], payment.id)

    def test_cancel_unknown_payment_returns_404(self):
        """POST /payments/{id}/cancel on a missing id returns 404."""
        with self._create_test_client(raise_server_exceptions=False) as test_client:
            self._login(test_client)
            response = test_client.post("/payments/999999/cancel")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND, response.text)
        self.assertEqual(response.json()["type"], "/errors/payment-not-found")

    def test_cancel_payment_in_locked_period_returns_409(self):
        """A payment dated within a locked fiscal period cannot be cancelled."""
        payment = self._create_payment(amount=150.0, pay_date=date(2025, 12, 22))
        self.test_company.sudo().write({"fiscalyear_lock_date": date(2025, 12, 31)})
        with self._create_test_client(raise_server_exceptions=False) as test_client:
            self._login(test_client)
            response = test_client.post(f"/payments/{payment.id}/cancel")
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT, response.text)
        self.assertEqual(response.json()["type"], "/errors/fiscal-lock-date")
        self.assertEqual(payment.state, "posted")

    def test_cancel_internal_transfer_cancels_both_legs(self):
        """Cancelling one leg of an internal transfer cancels its pair too."""
        outbound = self._create_payment(
            amount=500.0,
            payment_type="outbound",
            is_internal_transfer=True,
            destination_journal=self.journal_bank2,
        )
        paired = outbound.paired_internal_transfer_payment_id
        self.assertTrue(paired)
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.post(f"/payments/{outbound.id}/cancel")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertEqual(outbound.state, "cancel")
        self.assertEqual(paired.state, "cancel")

    def test_available_refund_amount_in_listing(self):
        """availableRefundAmount is the amount for a customer payment and 0 for
        a refund."""
        folio = self._folio()
        payment = self._create_payment(amount=100.0)
        payment.folio_ids = [Command.link(folio.id)]
        refund = self._create_payment(
            amount=50.0, payment_type="outbound", partner_type="customer"
        )
        with self._create_test_client() as test_client:
            self._login(test_client)
            items = self._items_by_id(
                test_client.get(f"/payments?pmsPropertyId={self.test_property.id}")
            )
        self.assertEqual(items[payment.id]["availableRefundAmount"], 100.0)
        self.assertEqual(items[refund.id]["availableRefundAmount"], 0.0)

    # ---------------------------------------------------------------
    # Property scope of the listing and the report: the test user only
    # works at test_property; the other property is of the same company.
    # ---------------------------------------------------------------
    def _other_property(self):
        other_property = self.env["pms.property"].create(
            {
                "name": "Property 2",
                "company_id": self.test_company.id,
                "default_pricelist_id": self.test_pricelist.id,
            }
        )
        other_journal = self.env["account.journal"].create(
            {
                "name": "Bank other property",
                "type": "bank",
                "code": "BNKOP",
                "company_id": self.test_company.id,
                "pms_property_ids": [Command.set(other_property.ids)],
            }
        )
        return other_property, other_journal

    def _shared_journal_payments(self):
        """A payment of each property on a journal both properties use."""
        other_property, _other_journal = self._other_property()
        shared = self.env["account.journal"].create(
            {
                "name": "Bank shared",
                "type": "bank",
                "code": "BNKSH",
                "company_id": self.test_company.id,
                "pms_property_ids": [
                    Command.set((self.test_property | other_property).ids)
                ],
            }
        )
        payments = []
        for pms_property in (self.test_property, other_property):
            payment = self._create_payment(journal=shared, post=False)
            payment.pms_property_id = pms_property
            payment.action_post()
            payments.append(payment)
        return payments

    def _patch_payments_pdf(self):
        helper_class = type(self.env["pms_api_payment.payment_router.helper"])
        return patch.object(
            helper_class,
            "_render_payments_pdf",
            return_value=Response(content=b"%PDF-1.4 fake"),
        )

    def test_report_ids_of_another_property_are_refused(self):
        own = self._create_payment()
        _other_property, other_journal = self._other_property()
        foreign = self._create_payment(journal=other_journal)
        with self._patch_payments_pdf() as render:
            with self._create_test_client() as test_client:
                self._login(test_client)
                with self.assertRaises(AccessDenied):
                    test_client.post(
                        f"/payments/report?format=pdf&ids={own.id}&ids={foreign.id}"
                    )
                render.assert_not_called()
                response = test_client.post(f"/payments/report?format=pdf&ids={own.id}")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertEqual(render.call_args[0][0], own)

    def test_report_of_another_property_is_refused(self):
        other_property, other_journal = self._other_property()
        self._create_payment(journal=other_journal)
        with self._patch_payments_pdf() as render:
            with self._create_test_client() as test_client:
                self._login(test_client)
                for property_id in (other_property.id, 999999999):
                    with self.subTest(property_id=property_id):
                        with self.assertRaises(AccessDenied):
                            test_client.post(
                                "/payments/report?format=pdf"
                                f"&pmsPropertyId={property_id}"
                            )
        render.assert_not_called()

    def test_list_of_another_property_is_refused_even_empty(self):
        other_property, other_journal = self._other_property()
        self._create_payment(journal=other_journal)
        with self._create_test_client() as test_client:
            self._login(test_client)
            for property_id in (other_property.id, 999999999):
                with self.subTest(property_id=property_id):
                    with self.assertRaises(AccessDenied):
                        test_client.get(
                            f"/payments?pmsPropertyId={property_id}&page=100"
                        )

    def test_shared_journal_lists_and_reports_the_user_payments_only(self):
        own, foreign = self._shared_journal_payments()
        with self._patch_payments_pdf() as render:
            with self._create_test_client() as test_client:
                self._login(test_client)
                items = self._items_by_id(
                    test_client.get(f"/payments?pmsPropertyId={self.test_property.id}")
                )
                response = test_client.post(
                    f"/payments/report?format=pdf&pmsPropertyId={self.test_property.id}"
                )
        self.assertIn(own.id, items)
        self.assertNotIn(foreign.id, items)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertIn(own, render.call_args[0][0])
        self.assertNotIn(foreign, render.call_args[0][0])

    def test_report_leaves_out_payments_of_another_company(self):
        other_company = self.env["res.company"].create({"name": "Company 2"})
        self.test_company.chart_template_id.try_loading(
            company=other_company, install_demo=False
        )
        other_bank = self.env["account.journal"].create(
            {
                "name": "Bank other company",
                "type": "bank",
                "code": "BNKOC",
                "company_id": other_company.id,
            }
        )
        own = self._create_payment()
        foreign = self._create_payment(journal=other_bank)
        self.assertFalse(foreign.pms_property_id)
        with self._patch_payments_pdf() as render:
            with self._create_test_client() as test_client:
                self._login(test_client)
                response = test_client.post(
                    f"/payments/report?format=pdf&ids={own.id}&ids={foreign.id}"
                )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertEqual(render.call_args[0][0], own)
