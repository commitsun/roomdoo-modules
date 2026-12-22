import datetime
from unittest.mock import patch

from fastapi import status

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools.misc import format_date

from odoo.addons.pms_fastapi.tests.common import CommonTestPmsApi


@tagged("post_install", "-at_install")
class TestFolioInvoicing(CommonTestPmsApi):
    """POST /folios/invoices (create) and PUT /invoices/{id} (edit).

    Exercises the module's invoicing orchestration: sale-line resolution,
    validation branches (RFC 9457 problems), draft rewrite and posted-invoice
    refund flow.
    """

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

        cls.room_type_class = cls.env["pms.room.type.class"].create(
            {"name": "Standard", "default_code": "STD"}
        )
        cls.room_type = cls.env["pms.room.type"].create(
            {
                "pms_property_ids": [cls.test_property.id],
                "name": "Double Test",
                "default_code": "DBL_Test",
                "class_id": cls.room_type_class.id,
            }
        )
        cls.room1 = cls.env["pms.room"].create(
            {
                "pms_property_id": cls.test_property.id,
                "name": "101",
                "room_type_id": cls.room_type.id,
                "capacity": 2,
            }
        )
        cls.sale_channel = cls.env["pms.sale.channel"].create(
            {"name": "Direct Test", "channel_type": "direct"}
        )
        # Simplified invoices need a dedicated sale journal; linking it as the
        # property's simplified journal flags it as such (is_simplified_invoice).
        cls.journal_simplified = cls.env["account.journal"].create(
            {
                "name": "Simplified Sales",
                "code": "SIMP",
                "type": "sale",
                "company_id": company.id,
                "pms_property_ids": [(6, 0, [cls.test_property.id])],
            }
        )
        cls.test_property.write(
            {"journal_simplified_invoice_id": cls.journal_simplified.id}
        )
        cls.guest = cls.env["res.partner"].create(
            {"firstname": "John", "lastname": "Doe"}
        )
        cls.customer = cls.env["res.partner"].create(
            {"firstname": "Bill", "lastname": "Payer", "vat": "ES12345678Z"}
        )
        cls.customer_no_id = cls.env["res.partner"].create(
            {"firstname": "No", "lastname": "Fiscal"}
        )
        # The invoicing API is built on the assumption that taxes are included
        # in the price, so pin the room product to a price-included sale tax:
        # the happy paths must exercise the supported configuration. The
        # price-excluded guard is covered by its own tests, which flip this
        # same tax to price-excluded.
        cls.sale_tax = cls.env["account.tax"].search(
            [("type_tax_use", "=", "sale"), ("company_id", "=", company.id)],
            limit=1,
        )
        cls.sale_tax.price_include = True
        cls.room_type.product_id.taxes_id = [Command.set(cls.sale_tax.ids)]

    # -- helpers -------------------------------------------------------
    def _confirmed_folio(self, nights=2, days_ahead=0, price=100.0):
        start = fields.date.today() + datetime.timedelta(days=days_ahead)
        folio = self.env["pms.folio"].create(
            {
                "pms_property_id": self.test_property.id,
                "partner_name": self.guest.name,
                "partner_id": self.guest.id,
            }
        )
        self.env["pms.reservation"].create(
            {
                "folio_id": folio.id,
                "room_type_id": self.room_type.id,
                "partner_id": self.guest.id,
                "adults": 1,
                "sale_channel_origin_id": self.sale_channel.id,
                "reservation_line_ids": [
                    (0, False, {"date": start + datetime.timedelta(days=i)})
                    for i in range(nights)
                ],
            }
        )
        folio.action_confirm()
        folio.reservation_ids.reservation_line_ids.write({"price": price})
        return folio

    def _room_line(self, folio):
        return folio.sale_line_ids.filtered(
            lambda line: not line.display_type and not line.is_downpayment
        )[:1]

    def _create_payload(self, line, qty=None, customer_id=None, validate=False):
        return {
            "validate": validate,
            "customerId": customer_id,
            "lines": [
                {
                    "saleLineId": line.id,
                    "description": "Room nights",
                    "quantityToInvoice": qty
                    if qty is not None
                    else line.qty_to_invoice,
                }
            ],
        }

    def _downpayment_invoice(self, folio, amount=50.0):
        # Mirror the structure the down-payment wizard produces: an invoice
        # tied to the folio whose line points at a down-payment folio.sale.line.
        # This is what account.move._is_downpayment() keys off.
        product = self.room_type.product_id
        line = self.env["folio.sale.line"].create(
            {
                "folio_id": folio.id,
                "name": "Down payment",
                "is_downpayment": True,
                "product_id": product.id,
                "product_uom": product.uom_id.id,
                # Nothing ordered: once invoiced, the line is left to deduct.
                "product_uom_qty": 0,
                "price_unit": amount,
                "default_invoice_to": self.customer.id,
            }
        )
        return self.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": self.customer.id,
                "folio_ids": [(6, 0, folio.ids)],
                "invoice_line_ids": [
                    (
                        0,
                        0,
                        {
                            "name": "Down payment",
                            "product_id": product.id,
                            "quantity": 1,
                            "price_unit": amount,
                            "folio_line_ids": [(6, 0, line.ids)],
                        },
                    )
                ],
            }
        )

    def _post_invoice(self, test_client, payload):
        return test_client.post("/folios/invoices", json=payload)

    # ------------------------------------------------------------------
    # POST /folios/invoices — happy paths
    # ------------------------------------------------------------------
    def test_create_invoice_draft_with_customer(self):
        folio = self._confirmed_folio()
        line = self._room_line(folio)
        self.assertGreater(line.qty_to_invoice, 0)
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = self._post_invoice(
                test_client,
                self._create_payload(line, customer_id=self.customer.id),
            )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.text)
        data = response.json()
        self.assertEqual(data["state"], "draft")
        self.assertIn(folio.id, [f["id"] for f in data["folios"]])

    def test_create_invoice_posted_when_validate_true(self):
        folio = self._confirmed_folio()
        line = self._room_line(folio)
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = self._post_invoice(
                test_client,
                self._create_payload(line, customer_id=self.customer.id, validate=True),
            )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.text)
        self.assertEqual(response.json()["state"], "posted")

    def _post_invoice_with_default_note(self, payload, folio, note):
        # Make the folio flow leave a default note on the invoice, as it does
        # when it copies the folio note or the company invoice terms.
        folio_cls = type(folio)
        create_invoices = folio_cls._create_invoices

        def _create_with_note(folios, *args, **kwargs):
            moves = create_invoices(folios, *args, **kwargs)
            moves.write({"narration": note})
            return moves

        with self._create_test_client() as test_client:
            self._login(test_client)
            with patch.object(folio_cls, "_create_invoices", _create_with_note):
                response = self._post_invoice(test_client, payload)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.text)
        return self.env["account.move"].browse(response.json()["id"])

    def test_create_invoice_keeps_default_narration_when_omitted(self):
        folio = self._confirmed_folio()
        line = self._room_line(folio)
        payload = self._create_payload(line, customer_id=self.customer.id)
        invoice = self._post_invoice_with_default_note(
            payload, folio, "DEFAULT_NOTE_MARKER"
        )
        self.assertIn("DEFAULT_NOTE_MARKER", invoice.narration or "")

    def test_create_invoice_keeps_default_narration_when_empty(self):
        folio = self._confirmed_folio()
        line = self._room_line(folio)
        payload = self._create_payload(line, customer_id=self.customer.id)
        payload["narration"] = ""
        invoice = self._post_invoice_with_default_note(
            payload, folio, "DEFAULT_NOTE_MARKER"
        )
        self.assertIn("DEFAULT_NOTE_MARKER", invoice.narration or "")

    def test_create_invoice_provided_narration_replaces_default(self):
        folio = self._confirmed_folio()
        line = self._room_line(folio)
        payload = self._create_payload(line, customer_id=self.customer.id)
        payload["narration"] = "Note typed by the user"
        invoice = self._post_invoice_with_default_note(
            payload, folio, "DEFAULT_NOTE_MARKER"
        )
        self.assertIn("Note typed by the user", invoice.narration or "")
        self.assertNotIn("DEFAULT_NOTE_MARKER", invoice.narration or "")

    def test_create_simplified_invoice_without_customer(self):
        folio = self._confirmed_folio()
        line = self._room_line(folio)
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = self._post_invoice(
                test_client, self._create_payload(line, customer_id=None)
            )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.text)
        data = response.json()
        self.assertEqual(data["invoiceType"], "outInvoice")
        # The 'various' simplified-invoice partner is an internal detail: the
        # API must report a simplified invoice as having no contact.
        self.assertIsNone(data["partner"])

    def test_get_simplified_invoice_hides_various_partner(self):
        folio = self._confirmed_folio()
        line = self._room_line(folio)
        with self._create_test_client() as test_client:
            self._login(test_client)
            created = self._post_invoice(
                test_client, self._create_payload(line, customer_id=None)
            )
            self.assertEqual(created.status_code, status.HTTP_201_CREATED, created.text)
            invoice_id = created.json()["id"]
            # The stored move is billed to the 'various' partner...
            various = self.env.ref("pms.various_pms_partner")
            self.assertEqual(
                self.env["account.move"].browse(invoice_id).partner_id, various
            )
            # ...but neither the detail nor the list endpoint leaks it.
            detail = test_client.get(f"/invoices/{invoice_id}")
            self.assertEqual(detail.status_code, status.HTTP_200_OK, detail.text)
            self.assertIsNone(detail.json()["partner"])
            listed = test_client.get("/invoices")
            self.assertEqual(listed.status_code, status.HTTP_200_OK, listed.text)
        row = next(item for item in listed.json()["items"] if item["id"] == invoice_id)
        self.assertIsNone(row["partner"])

    # ------------------------------------------------------------------
    # POST /folios/invoices — validation branches
    # ------------------------------------------------------------------
    def test_create_invoice_duplicate_sale_lines(self):
        folio = self._confirmed_folio()
        line = self._room_line(folio)
        payload = {
            "validate": False,
            "customerId": self.customer.id,
            "lines": [
                {"saleLineId": line.id, "description": "a", "quantityToInvoice": 1},
                {"saleLineId": line.id, "description": "b", "quantityToInvoice": 1},
            ],
        }
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = self._post_invoice(test_client, payload)
        self.assertEqual(
            response.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, response.text
        )
        self.assertEqual(response.json()["type"], "/errors/duplicate-sale-lines")

    def test_create_invoice_sale_line_not_found(self):
        payload = {
            "validate": False,
            "customerId": self.customer.id,
            "lines": [
                {
                    "saleLineId": 999999999,
                    "description": "x",
                    "quantityToInvoice": 1,
                }
            ],
        }
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = self._post_invoice(test_client, payload)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND, response.text)
        self.assertEqual(response.json()["type"], "/errors/sale-lines-not-found")

    def test_create_invoice_rejects_section_line(self):
        folio = self._confirmed_folio()
        section = self.env["folio.sale.line"].create(
            {"folio_id": folio.id, "display_type": "line_section", "name": "Section"}
        )
        payload = {
            "validate": False,
            "customerId": self.customer.id,
            "lines": [
                {"saleLineId": section.id, "description": "s", "quantityToInvoice": 1}
            ],
        }
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = self._post_invoice(test_client, payload)
        self.assertEqual(
            response.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, response.text
        )
        self.assertEqual(response.json()["type"], "/errors/invalid-sale-line")

    def test_create_invoice_quantity_exceeds_pending(self):
        folio = self._confirmed_folio()
        line = self._room_line(folio)
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = self._post_invoice(
                test_client,
                self._create_payload(line, qty=999, customer_id=self.customer.id),
            )
        self.assertEqual(
            response.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, response.text
        )
        self.assertEqual(response.json()["type"], "/errors/quantity-exceeds-pending")

    def test_create_invoice_customer_not_found(self):
        folio = self._confirmed_folio()
        line = self._room_line(folio)
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = self._post_invoice(
                test_client, self._create_payload(line, customer_id=999999999)
            )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND, response.text)

    def test_create_invoice_customer_fails_validation(self):
        folio = self._confirmed_folio()
        line = self._room_line(folio)
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = self._post_invoice(
                test_client,
                self._create_payload(line, customer_id=self.customer_no_id.id),
            )
        self.assertEqual(
            response.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, response.text
        )
        self.assertEqual(response.json()["type"], "/errors/invoicing-validation-failed")

    def test_create_invoice_simplified_limit_exceeded(self):
        folio = self._confirmed_folio()
        line = self._room_line(folio)
        self.test_property.write({"max_amount_simplified_invoice": 1.0})
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = self._post_invoice(
                test_client, self._create_payload(line, customer_id=None)
            )
        self.test_property.write({"max_amount_simplified_invoice": 0.0})
        self.assertEqual(
            response.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, response.text
        )
        self.assertEqual(
            response.json()["type"], "/errors/simplified-invoice-limit-exceeded"
        )

    def test_create_invoice_multiple_properties(self):
        folio_a = self._confirmed_folio()
        line_a = self._room_line(folio_a)

        property_b = self.env["pms.property"].create(
            {
                "name": "Property B",
                "company_id": self.test_company.id,
                "default_pricelist_id": self.test_pricelist.id,
                "user_ids": [(6, 0, [self.test_user.id])],
            }
        )
        self.room_type.write({"pms_property_ids": [(4, property_b.id)]})
        self.env["pms.room"].create(
            {
                "pms_property_id": property_b.id,
                "name": "201",
                "room_type_id": self.room_type.id,
                "capacity": 2,
            }
        )
        folio_b = self.env["pms.folio"].create(
            {
                "pms_property_id": property_b.id,
                "partner_name": self.guest.name,
                "partner_id": self.guest.id,
            }
        )
        self.env["pms.reservation"].create(
            {
                "folio_id": folio_b.id,
                "room_type_id": self.room_type.id,
                "partner_id": self.guest.id,
                "adults": 1,
                "sale_channel_origin_id": self.sale_channel.id,
                "reservation_line_ids": [(0, False, {"date": fields.date.today()})],
            }
        )
        folio_b.action_confirm()
        folio_b.reservation_ids.reservation_line_ids.write({"price": 100.0})
        line_b = self._room_line(folio_b)

        payload = {
            "validate": False,
            "customerId": self.customer.id,
            "lines": [
                {"saleLineId": line_a.id, "description": "a", "quantityToInvoice": 1},
                {"saleLineId": line_b.id, "description": "b", "quantityToInvoice": 1},
            ],
        }
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = self._post_invoice(test_client, payload)
        self.assertEqual(
            response.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, response.text
        )
        self.assertEqual(response.json()["type"], "/errors/multiple-properties")

    def test_create_invoice_rolls_back_on_move_error(self):
        # A receivable account with a wrong account_type makes the core
        # constraint _check_payable_receivable raise while account.move is
        # being created. Odoo constraints run after the INSERT, so without a
        # savepoint around the attempt the move would get committed even
        # though the endpoint returns an error. The request must fail AND
        # leave no orphan move behind.
        folio = self._confirmed_folio()
        line = self._room_line(folio)
        bad_account = self.env["account.account"].create(
            {
                "name": "Wrong Receivable",
                "code": "TESTBADRCV",
                "account_type": "asset_current",
                "company_id": self.test_company.id,
            }
        )
        self.customer.with_company(
            self.test_company
        ).property_account_receivable_id = bad_account
        move_domain = [("folio_ids", "in", folio.ids)]
        self.assertEqual(self.env["account.move"].search_count(move_domain), 0)
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = self._post_invoice(
                test_client,
                self._create_payload(line, customer_id=self.customer.id),
            )
        self.assertEqual(
            response.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, response.text
        )
        self.assertEqual(
            self.env["account.move"].search_count(move_domain),
            0,
            "A failed invoice creation must not leave an orphan move.",
        )

    # ------------------------------------------------------------------
    # POST /folios/invoices — downpaymentLines
    # ------------------------------------------------------------------
    def test_create_invoice_with_downpayment_invoice(self):
        # A valid down-payment invoice passes resolution/validation and reaches
        # invoice creation. The actual deduction is folio invoicing machinery
        # (pms), not asserted here.
        folio = self._confirmed_folio()
        line = self._room_line(folio)
        downpayment = self._downpayment_invoice(folio)
        payload = self._create_payload(line, customer_id=self.customer.id)
        payload["downpaymentLines"] = [downpayment.id]
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = self._post_invoice(test_client, payload)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.text)
        self.assertEqual(response.json()["state"], "draft")

    def test_create_invoice_downpayment_not_found(self):
        folio = self._confirmed_folio()
        line = self._room_line(folio)
        payload = self._create_payload(line, customer_id=self.customer.id)
        payload["downpaymentLines"] = [999999999]
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = self._post_invoice(test_client, payload)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND, response.text)
        self.assertEqual(response.json()["type"], "/errors/downpayment-lines-not-found")

    def test_create_invoice_rejects_non_downpayment_as_downpayment(self):
        folio = self._confirmed_folio()
        line = self._room_line(folio)
        # A regular invoice (no down-payment lines) is not a down payment.
        regular_invoice = self.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": self.customer.id,
                "folio_ids": [(6, 0, folio.ids)],
            }
        )
        payload = self._create_payload(line, customer_id=self.customer.id)
        payload["downpaymentLines"] = [regular_invoice.id]
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = self._post_invoice(test_client, payload)
        self.assertEqual(
            response.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, response.text
        )
        self.assertEqual(response.json()["type"], "/errors/invalid-downpayment-line")

    def test_create_invoice_downpayment_out_of_scope(self):
        folio = self._confirmed_folio()
        line = self._room_line(folio)
        # Different dates so the single test room stays available.
        other_folio = self._confirmed_folio(days_ahead=30)
        downpayment = self._downpayment_invoice(other_folio)
        payload = self._create_payload(line, customer_id=self.customer.id)
        payload["downpaymentLines"] = [downpayment.id]
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = self._post_invoice(test_client, payload)
        self.assertEqual(
            response.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, response.text
        )
        self.assertEqual(
            response.json()["type"], "/errors/downpayment-line-out-of-scope"
        )

    def test_create_invoice_duplicate_downpayment_lines(self):
        folio = self._confirmed_folio()
        line = self._room_line(folio)
        downpayment = self._downpayment_invoice(folio)
        payload = self._create_payload(line, customer_id=self.customer.id)
        payload["downpaymentLines"] = [downpayment.id, downpayment.id]
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = self._post_invoice(test_client, payload)
        self.assertEqual(
            response.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, response.text
        )
        self.assertEqual(response.json()["type"], "/errors/duplicate-downpayment-lines")

    # ------------------------------------------------------------------
    # GET /folios/{id}/down-payment-invoices
    # ------------------------------------------------------------------
    def test_down_payment_invoices_exclude_the_invoices_that_deduct_them(self):
        folio = self._confirmed_folio()
        downpayment = self._downpayment_invoice(folio)
        with self._create_test_client() as test_client:
            self._login(test_client)
            self._create_invoice_with_downpayment(test_client, folio, downpayment)
            response = test_client.get(f"/folios/{folio.id}/down-payment-invoices")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertEqual(
            [invoice["id"] for invoice in response.json()], downpayment.ids
        )

    # ------------------------------------------------------------------
    # GET /invoices/{id} — detail
    # ------------------------------------------------------------------
    def test_get_invoice_detail_lists_folios_of_all_lines(self):
        folio_a = self._confirmed_folio()
        folio_b = self._confirmed_folio(days_ahead=30)
        payload = self._create_payload(
            self._room_line(folio_a), customer_id=self.customer.id
        )
        payload["lines"] += self._create_payload(self._room_line(folio_b))["lines"]
        with self._create_test_client() as test_client:
            self._login(test_client)
            created = self._post_invoice(test_client, payload)
            self.assertEqual(created.status_code, status.HTTP_201_CREATED, created.text)
            response = test_client.get(f"/invoices/{created.json()['id']}")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertCountEqual(
            [folio["id"] for folio in response.json()["folios"]],
            (folio_a | folio_b).ids,
        )

    # ------------------------------------------------------------------
    # PUT /invoices/{id} — edit
    # ------------------------------------------------------------------
    def _create_draft_invoice(self, test_client, folio, qty=1):
        line = self._room_line(folio)
        response = self._post_invoice(
            test_client,
            self._create_payload(line, qty=qty, customer_id=self.customer.id),
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.text)
        return response.json()["id"], line

    def _edit_payload(self, line, quantity=1, partner=None):
        return {
            "partner": (partner or self.customer).id,
            "invoiceDate": None,
            "invoiceDateDue": None,
            "narration": "",
            "folioLines": [
                {"id": line.id, "quantity": quantity, "description": "Edited"}
            ],
            "downpaymentLines": [],
        }

    def _create_invoice_with_downpayment(
        self, test_client, folio, downpayment, qty=2, validate=False
    ):
        payload = self._create_payload(
            self._room_line(folio),
            qty=qty,
            customer_id=self.customer.id,
            validate=validate,
        )
        payload["downpaymentLines"] = downpayment.ids
        response = self._post_invoice(test_client, payload)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.text)
        return self.env["account.move"].browse(response.json()["id"])

    def _create_two_folio_invoice(self, test_client):
        # Different dates so the single test room stays available.
        lines = self._room_line(self._confirmed_folio()) | self._room_line(
            self._confirmed_folio(days_ahead=30)
        )
        payload = self._create_payload(lines[0], customer_id=self.customer.id)
        payload["lines"] += self._create_payload(lines[1])["lines"]
        response = self._post_invoice(test_client, payload)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.text)
        return self.env["account.move"].browse(response.json()["id"]), lines

    def _edit_lines_payload(self, lines):
        payload = self._edit_payload(lines[0], quantity=2)
        for line in lines[1:]:
            payload["folioLines"] += self._edit_payload(line, quantity=2)["folioLines"]
        return payload

    def test_edit_invoice_not_found(self):
        folio = self._confirmed_folio()
        line = self._room_line(folio)
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.put(
                "/invoices/999999999", json=self._edit_payload(line)
            )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND, response.text)

    def test_edit_draft_invoice_rewrites_in_place(self):
        folio = self._confirmed_folio()
        with self._create_test_client() as test_client:
            self._login(test_client)
            invoice_id, line = self._create_draft_invoice(test_client, folio, qty=2)
            response = test_client.put(
                f"/invoices/{invoice_id}",
                json=self._edit_payload(line, quantity=1),
            )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        data = response.json()
        self.assertEqual(data["id"], invoice_id)
        self.assertEqual(data["state"], "draft")
        folio_line = next(fl for fl in data["folioLines"] if fl["id"] == line.id)
        self.assertEqual(folio_line["quantity"], 1)

    def test_edit_draft_invoice_with_two_folios(self):
        with self._create_test_client() as test_client:
            self._login(test_client)
            invoice, lines = self._create_two_folio_invoice(test_client)
            response = test_client.put(
                f"/invoices/{invoice.id}", json=self._edit_lines_payload(lines)
            )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        data = response.json()
        self.assertEqual(data["id"], invoice.id)
        self.assertCountEqual(
            [(line["id"], line["description"]) for line in data["folioLines"]],
            [(line.id, "Edited") for line in lines],
        )
        # Each folio keeps its section right before its lines.
        self.assertEqual(
            invoice.invoice_line_ids.sorted("sequence").mapped(
                lambda line: (line.display_type, line.folio_line_ids.folio_id.id)
            ),
            [
                (display_type, folio.id)
                for folio in lines.folio_id
                for display_type in ("line_section", "product")
            ],
        )

    def test_edit_draft_invoice_references_follow_the_folios(self):
        folio_a = self._confirmed_folio()
        folio_b = self._confirmed_folio(days_ahead=30)
        line_b = self._room_line(folio_b)
        with self._create_test_client() as test_client:
            self._login(test_client)
            invoice_id, line_a = self._create_draft_invoice(test_client, folio_a)
            invoice = self.env["account.move"].browse(invoice_id)
            response = test_client.put(
                f"/invoices/{invoice_id}",
                json=self._edit_lines_payload(line_a | line_b),
            )
            self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
            names = {folio_a.name, folio_b.name}
            self.assertEqual(set(invoice.ref.split(", ")), names)
            self.assertEqual(set(invoice.invoice_origin.split(", ")), names)
            self.assertFalse(invoice.payment_reference)
            response = test_client.put(
                f"/invoices/{invoice_id}", json=self._edit_lines_payload(line_b)
            )
            self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertEqual(invoice.ref, folio_b.name)
        self.assertEqual(invoice.invoice_origin, folio_b.name)
        self.assertEqual(invoice.payment_reference, folio_b.name)

    def test_edit_draft_invoice_same_folio_keeps_reference(self):
        folio = self._confirmed_folio()
        with self._create_test_client() as test_client:
            self._login(test_client)
            invoice_id, line = self._create_draft_invoice(test_client, folio)
            invoice = self.env["account.move"].browse(invoice_id)
            invoice.ref = "Customer order 42"
            response = test_client.put(
                f"/invoices/{invoice_id}", json=self._edit_payload(line)
            )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertEqual(invoice.ref, "Customer order 42")

    def test_edit_invoice_simplified_limit_exceeded(self):
        folio = self._confirmed_folio()
        line_b = self._room_line(self._confirmed_folio(days_ahead=30))
        with self._create_test_client() as test_client:
            self._login(test_client)
            invoice_id, line_a = self._create_draft_invoice(test_client, folio)
            payload = self._edit_lines_payload(line_a | line_b)
            payload["partner"] = None
            self.test_property.max_amount_simplified_invoice = 300
            response = test_client.put(f"/invoices/{invoice_id}", json=payload)
        self.assertEqual(
            response.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, response.text
        )
        self.assertEqual(
            response.json()["type"], "/errors/simplified-invoice-limit-exceeded"
        )

    def test_edit_draft_invoice_with_downpayment(self):
        folio = self._confirmed_folio()
        downpayment = self._downpayment_invoice(folio)
        with self._create_test_client() as test_client:
            self._login(test_client)
            invoice = self._create_invoice_with_downpayment(
                test_client, folio, downpayment
            )
            self.assertEqual(invoice.amount_total, 150)
            payload = self._payload_from_detail(test_client, invoice.id)
            self.assertEqual(payload["downpaymentLines"], downpayment.ids)
            payload["folioLines"][0]["description"] = "Edited"
            response = test_client.put(f"/invoices/{invoice.id}", json=payload)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertEqual(invoice.amount_total, 150)
        self.assertEqual(
            invoice.invoice_line_ids.sorted(
                lambda line: (line.sequence, line.id)
            ).mapped(
                lambda line: (line.display_type, line.folio_line_ids.is_downpayment)
            ),
            [
                ("line_section", False),
                ("product", False),
                ("line_section", False),
                ("product", True),
            ],
        )

    def test_edit_invoice_downpayment_already_deducted(self):
        folio = self._confirmed_folio()
        downpayment = self._downpayment_invoice(folio)
        with self._create_test_client() as test_client:
            self._login(test_client)
            self._create_invoice_with_downpayment(
                test_client, folio, downpayment, qty=1
            )
            invoice_id, line = self._create_draft_invoice(test_client, folio, qty=1)
            payload = self._edit_payload(line)
            payload["downpaymentLines"] = downpayment.ids
            response = test_client.put(f"/invoices/{invoice_id}", json=payload)
        self.assertEqual(
            response.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, response.text
        )
        self.assertIn(
            "/errors/downpayment-not-available",
            [error["type"] for error in response.json()["errors"]],
        )

    def test_edit_draft_invoice_null_date_clears_it(self):
        folio = self._confirmed_folio()
        line = self._room_line(folio)
        payload = self._create_payload(line, customer_id=self.customer.id)
        payload["invoiceDate"] = fields.Date.to_string(
            fields.Date.today() - datetime.timedelta(days=3)
        )
        with self._create_test_client() as test_client:
            self._login(test_client)
            created = self._post_invoice(test_client, payload)
            self.assertEqual(created.status_code, status.HTTP_201_CREATED, created.text)
            invoice = self.env["account.move"].browse(created.json()["id"])
            self.assertTrue(invoice.invoice_date)
            response = test_client.put(
                f"/invoices/{invoice.id}", json=self._edit_payload(line)
            )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertIsNone(response.json()["invoiceDate"])
        self.assertFalse(invoice.invoice_date)

    def test_edit_posted_invoice_requires_refund_confirmation(self):
        folio = self._confirmed_folio()
        with self._create_test_client() as test_client:
            self._login(test_client)
            invoice_id, line = self._create_draft_invoice(test_client, folio, qty=1)
            validate = test_client.post(f"/invoices/{invoice_id}/validate")
            self.assertEqual(validate.status_code, status.HTTP_200_OK, validate.text)
            response = test_client.put(
                f"/invoices/{invoice_id}", json=self._edit_payload(line, quantity=1)
            )
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT, response.text)
        self.assertEqual(
            response.json()["type"],
            "/errors/invoice-refund-confirmation-required",
        )

    def test_edit_posted_invoice_with_confirm_refund_creates_replacement(self):
        folio = self._confirmed_folio()
        with self._create_test_client() as test_client:
            self._login(test_client)
            invoice_id, line = self._create_draft_invoice(test_client, folio, qty=1)
            test_client.post(f"/invoices/{invoice_id}/validate")
            response = test_client.put(
                f"/invoices/{invoice_id}?confirmRefund=true",
                json=self._edit_payload(line, quantity=1),
            )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        data = response.json()
        self.assertNotEqual(data["id"], invoice_id)
        self.assertIsNotNone(data["replaces"])
        self.assertEqual(data["replaces"]["id"], invoice_id)

    def test_edit_posted_invoice_with_two_folios(self):
        with self._create_test_client() as test_client:
            self._login(test_client)
            invoice, lines = self._create_two_folio_invoice(test_client)
            validate = test_client.post(f"/invoices/{invoice.id}/validate")
            self.assertEqual(validate.status_code, status.HTTP_200_OK, validate.text)
            response = test_client.put(
                f"/invoices/{invoice.id}",
                params={"confirmRefund": True},
                json=self._edit_lines_payload(lines),
            )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        data = response.json()
        self.assertEqual(data["replaces"]["id"], invoice.id)
        self.assertCountEqual([line["id"] for line in data["folioLines"]], lines.ids)

    def test_edit_replacement_invoice_again(self):
        folio = self._confirmed_folio()
        downpayment = self._downpayment_invoice(folio)
        downpayment.action_post()
        with self._create_test_client() as test_client:
            self._login(test_client)
            invoice = self._create_invoice_with_downpayment(
                test_client, folio, downpayment, validate=True
            )
            # Posted invoice -> draft that replaces it -> same draft again.
            invoice_id = invoice.id
            for description in ("Edited", "Edited again"):
                payload = self._payload_from_detail(test_client, invoice_id)
                self.assertEqual(payload["downpaymentLines"], downpayment.ids)
                payload["folioLines"][0]["description"] = description
                response = test_client.put(
                    f"/invoices/{invoice_id}",
                    params={"confirmRefund": True},
                    json=payload,
                )
                self.assertEqual(
                    response.status_code, status.HTTP_200_OK, response.text
                )
                data = response.json()
                self.assertEqual(data["totalAmount"], 150)
                self.assertEqual(data["replaces"]["id"], invoice.id)
                invoice_id = data["id"]

    def test_edit_refunded_invoice_is_refused(self):
        folio = self._confirmed_folio()
        with self._create_test_client() as test_client:
            self._login(test_client)
            invoice_id, line = self._create_draft_invoice(test_client, folio, qty=2)
            test_client.post(f"/invoices/{invoice_id}/validate")
            payload = self._edit_payload(line, quantity=2)
            for expected_status in (status.HTTP_200_OK, status.HTTP_409_CONFLICT):
                response = test_client.put(
                    f"/invoices/{invoice_id}",
                    params={"confirmRefund": True},
                    json=payload,
                )
                self.assertEqual(response.status_code, expected_status, response.text)
        self.assertEqual(response.json()["type"], "/errors/invoice-not-editable")

    def test_edit_invoice_composition_already_invoiced(self):
        folio = self._confirmed_folio()
        with self._create_test_client() as test_client:
            self._login(test_client)
            # Two drafts share the same sale line (partial invoices).
            _first_id, line = self._create_draft_invoice(test_client, folio, qty=1)
            second_id, _line = self._create_draft_invoice(test_client, folio, qty=1)
            response = test_client.put(
                f"/invoices/{second_id}", json=self._edit_payload(line, quantity=1)
            )
        self.assertEqual(
            response.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, response.text
        )
        self.assertEqual(response.json()["type"], "/errors/invoice-composition-invalid")

    def test_edit_invoice_partner_fails_validation(self):
        folio = self._confirmed_folio()
        with self._create_test_client() as test_client:
            self._login(test_client)
            invoice_id, line = self._create_draft_invoice(test_client, folio, qty=1)
            response = test_client.put(
                f"/invoices/{invoice_id}",
                json=self._edit_payload(line, partner=self.customer_no_id),
            )
        self.assertEqual(
            response.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, response.text
        )
        self.assertEqual(response.json()["type"], "/errors/invoicing-validation-failed")

    def test_edit_invoice_to_simplified_with_null_partner(self):
        # Editing with partner=null converts the invoice to simplified (billed
        # to the internal 'various' partner) and the response hides it.
        folio = self._confirmed_folio()
        with self._create_test_client() as test_client:
            self._login(test_client)
            invoice_id, line = self._create_draft_invoice(test_client, folio, qty=1)
            payload = self._edit_payload(line, quantity=1)
            payload["partner"] = None
            response = test_client.put(f"/invoices/{invoice_id}", json=payload)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertIsNone(response.json()["partner"])
        various = self.env.ref("pms.various_pms_partner")
        self.assertEqual(
            self.env["account.move"].browse(invoice_id).partner_id, various
        )

    # ------------------------------------------------------------------
    # Transaction safety — a failure after a mutation must roll back
    # ------------------------------------------------------------------
    def test_edit_draft_invoice_rolls_back_on_failure(self):
        # _edit_draft_invoice unlinks the draft's lines and then rebuilds them.
        # If the rebuild step fails, the savepoint must restore the lines
        # instead of leaving the draft emptied.
        folio = self._confirmed_folio()
        helper_cls = type(self.env["pms_api_invoice.invoice_router.helper"])

        def _boom(helper, *args, **kwargs):
            helper._raise_problem(422, "/errors/injected-failure", "Injected", "boom")

        with self._create_test_client() as test_client:
            self._login(test_client)
            invoice_id, line = self._create_draft_invoice(test_client, folio, qty=2)
            with patch.object(helper_cls, "_edit_compute_invoice_vals", _boom):
                response = test_client.put(
                    f"/invoices/{invoice_id}",
                    json=self._edit_payload(line, quantity=1),
                )
        self.assertEqual(
            response.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, response.text
        )
        invoice = self.env["account.move"].browse(invoice_id)
        self.assertTrue(
            invoice.invoice_line_ids,
            "A rolled-back edit must leave the draft's lines intact.",
        )

    def test_edit_posted_invoice_rolls_back_on_failure(self):
        # _edit_posted_invoice reverses the invoice (posted credit note) before
        # rebuilding. If the rebuild fails, the savepoint must roll back so no
        # orphan credit note is committed and the original stays posted.
        folio = self._confirmed_folio()
        helper_cls = type(self.env["pms_api_invoice.invoice_router.helper"])

        def _boom(helper, *args, **kwargs):
            helper._raise_problem(422, "/errors/injected-failure", "Injected", "boom")

        with self._create_test_client() as test_client:
            self._login(test_client)
            invoice_id, line = self._create_draft_invoice(test_client, folio, qty=1)
            self.assertEqual(
                test_client.post(f"/invoices/{invoice_id}/validate").status_code,
                status.HTTP_200_OK,
            )
            moves_before = self.env["account.move"].search_count(
                [("company_id", "=", self.test_company.id)]
            )
            with patch.object(helper_cls, "_edit_compute_invoice_vals", _boom):
                response = test_client.put(
                    f"/invoices/{invoice_id}?confirmRefund=true",
                    json=self._edit_payload(line, quantity=1),
                )
        self.assertEqual(
            response.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, response.text
        )
        invoice = self.env["account.move"].browse(invoice_id)
        self.assertEqual(invoice.state, "posted")
        self.assertEqual(
            self.env["account.move"].search_count(
                [("company_id", "=", self.test_company.id)]
            ),
            moves_before,
            "The reversal credit note must be rolled back, leaving no orphan move.",
        )

    def _posted_invoice_dated(self, test_client, folio, days_ago):
        """Create and validate an invoice dated `days_ago` days before today."""
        invoice_id, line = self._create_draft_invoice(test_client, folio, qty=1)
        invoice = self.env["account.move"].browse(invoice_id)
        invoice.invoice_date = fields.Date.context_today(invoice) - datetime.timedelta(
            days=days_ago
        )
        self.assertEqual(
            test_client.post(f"/invoices/{invoice_id}/validate").status_code,
            status.HTTP_200_OK,
        )
        invoice.invalidate_recordset()
        return invoice, line

    def test_edit_posted_invoice_replacement_drops_original_dates(self):
        # The client sends back the dates it loaded from the original. Copied
        # to the replacement, they would date it before its own refund.
        folio = self._confirmed_folio()
        with self._create_test_client() as test_client:
            self._login(test_client)
            invoice, line = self._posted_invoice_dated(test_client, folio, 3)
            today = fields.Date.context_today(invoice)
            payload = self._edit_payload(line, quantity=1)
            payload["invoiceDate"] = invoice.invoice_date.isoformat()
            payload["invoiceDateDue"] = invoice.invoice_date_due.isoformat()
            response = test_client.put(
                f"/invoices/{invoice.id}?confirmRefund=true", json=payload
            )
            self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
            data = response.json()
            self.assertIsNone(data["invoiceDate"])
            replacement = self.env["account.move"].browse(data["id"])
            self.assertFalse(replacement.invoice_date)
            self.assertGreaterEqual(replacement.invoice_date_due, today)
            self.assertEqual(invoice.reversal_move_id.invoice_date, today)
            self.assertEqual(
                test_client.post(f"/invoices/{replacement.id}/validate").status_code,
                status.HTTP_200_OK,
            )
        replacement.invalidate_recordset()
        self.assertEqual(replacement.invoice_date, today)

    def test_edit_posted_invoice_replacement_keeps_changed_date(self):
        folio = self._confirmed_folio()
        with self._create_test_client() as test_client:
            self._login(test_client)
            invoice, line = self._posted_invoice_dated(test_client, folio, 3)
            chosen = fields.Date.context_today(invoice) + datetime.timedelta(days=1)
            payload = self._edit_payload(line, quantity=1)
            payload["invoiceDate"] = chosen.isoformat()
            response = test_client.put(
                f"/invoices/{invoice.id}?confirmRefund=true", json=payload
            )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        replacement = self.env["account.move"].browse(response.json()["id"])
        self.assertEqual(replacement.invoice_date, chosen)
        self.assertEqual(replacement.date, chosen)

    def test_edit_posted_invoice_replacement_rejects_date_before_refund(self):
        folio = self._confirmed_folio()
        with self._create_test_client() as test_client:
            self._login(test_client)
            invoice, line = self._posted_invoice_dated(test_client, folio, 3)
            moves_before = self.env["account.move"].search_count(
                [("company_id", "=", self.test_company.id)]
            )
            payload = self._edit_payload(line, quantity=1)
            payload["invoiceDate"] = (
                fields.Date.context_today(invoice) - datetime.timedelta(days=1)
            ).isoformat()
            response = test_client.put(
                f"/invoices/{invoice.id}?confirmRefund=true", json=payload
            )
        self.assertEqual(
            response.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, response.text
        )
        self.assertEqual(response.json()["type"], "/errors/invoice-date-before-refund")
        invoice.invalidate_recordset()
        self.assertEqual(invoice.state, "posted")
        self.assertEqual(
            self.env["account.move"].search_count(
                [("company_id", "=", self.test_company.id)]
            ),
            moves_before,
            "The original must be left as it was: no refund, no replacement.",
        )

    def _payload_from_detail(self, test_client, invoice_id):
        """Build the edit request a client sends back after reading an invoice."""
        detail = test_client.get(f"/invoices/{invoice_id}").json()
        return {
            "partner": detail["partner"]["id"] if detail["partner"] else None,
            "invoiceDate": detail["invoiceDate"],
            "invoiceDateDue": detail["invoiceDateDue"],
            "narration": detail["narration"],
            "folioLines": detail["folioLines"],
            "downpaymentLines": detail["downpaymentLines"],
        }

    def test_edit_posted_invoice_only_narration_is_written_in_place(self):
        folio = self._confirmed_folio()
        with self._create_test_client() as test_client:
            self._login(test_client)
            invoice, _line = self._posted_invoice_dated(test_client, folio, 3)
            moves_before = self.env["account.move"].search_count(
                [("company_id", "=", self.test_company.id)]
            )
            payload = self._payload_from_detail(test_client, invoice.id)
            payload["narration"] = "New terms"
            response = test_client.put(f"/invoices/{invoice.id}", json=payload)
            self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
            self.assertEqual(response.json()["id"], invoice.id)
            # A client that still asks for the refund gets the same answer.
            payload["narration"] = "Newer terms"
            response = test_client.put(
                f"/invoices/{invoice.id}?confirmRefund=true", json=payload
            )
            self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
            self.assertEqual(response.json()["id"], invoice.id)
        invoice.invalidate_recordset()
        self.assertEqual(invoice.state, "posted")
        self.assertIn("Newer terms", invoice.narration)
        self.assertFalse(invoice.reversal_move_id)
        self.assertEqual(
            self.env["account.move"].search_count(
                [("company_id", "=", self.test_company.id)]
            ),
            moves_before,
            "No refund and no replacement: only the notes change.",
        )

    def test_edit_posted_invoice_with_downpayment_only_narration(self):
        folio = self._confirmed_folio()
        downpayment = self._downpayment_invoice(folio)
        downpayment.action_post()
        with self._create_test_client() as test_client:
            self._login(test_client)
            invoice = self._create_invoice_with_downpayment(
                test_client, folio, downpayment, validate=True
            )
            payload = self._payload_from_detail(test_client, invoice.id)
            payload["downpaymentLines"] = downpayment.ids
            payload["narration"] = "Only the notes"
            response = test_client.put(f"/invoices/{invoice.id}", json=payload)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertEqual(response.json()["id"], invoice.id)
        self.assertFalse(invoice.reversal_move_id)

    def test_edit_posted_invoice_narration_and_line_still_refunds(self):
        folio = self._confirmed_folio()
        with self._create_test_client() as test_client:
            self._login(test_client)
            invoice, _line = self._posted_invoice_dated(test_client, folio, 3)
            payload = self._payload_from_detail(test_client, invoice.id)
            payload["narration"] = "New terms"
            payload["folioLines"][0]["description"] = "Another concept"
            response = test_client.put(f"/invoices/{invoice.id}", json=payload)
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT, response.text)
        self.assertEqual(
            response.json()["type"],
            "/errors/invoice-refund-confirmation-required",
        )
        invoice.invalidate_recordset()
        self.assertNotIn("New terms", invoice.narration or "")

    def test_validate_invoice_rolls_back_on_post_failure(self):
        # If action_post mutates and then raises, the savepoint must roll back
        # so the invoice is not left partially posted.
        folio = self._confirmed_folio()
        move_cls = type(self.env["account.move"])
        marker = "ROLLED_BACK_MARKER"

        def _boom(moves, *args, **kwargs):
            moves.write({"narration": marker})
            raise UserError("boom")

        with self._create_test_client() as test_client:
            self._login(test_client)
            invoice_id, _line = self._create_draft_invoice(test_client, folio, qty=1)
            with patch.object(move_cls, "action_post", _boom):
                response = test_client.post(f"/invoices/{invoice_id}/validate")
        self.assertEqual(
            response.status_code, status.HTTP_400_BAD_REQUEST, response.text
        )
        invoice = self.env["account.move"].browse(invoice_id)
        self.assertEqual(invoice.state, "draft")
        self.assertNotEqual(
            invoice.narration or "",
            marker,
            "The write done before the post failure must be rolled back.",
        )

    # ------------------------------------------------------------------
    # Chronology — a dated draft blocks the later invoices of its journal
    # ------------------------------------------------------------------
    def test_validate_invoice_names_the_draft_that_blocks_it(self):
        dated_folio = self._confirmed_folio()
        # Different dates so the single test room stays available.
        folio = self._confirmed_folio(days_ahead=30)
        year = fields.Date.today().year
        with self._create_test_client() as test_client:
            self._login(test_client)
            dated_id, dated_line = self._create_draft_invoice(test_client, dated_folio)
            invoice_id, _line = self._create_draft_invoice(test_client, folio)
            dated = self.env["account.move"].browse(dated_id)
            invoice = self.env["account.move"].browse(invoice_id)
            dated.journal_id.check_chronology = True
            dated.invoice_date = datetime.date(year, 1, 1)
            invoice.invoice_date = datetime.date(year, 1, 2)

            blocked = test_client.post(f"/invoices/{invoice_id}/validate")
            test_client.put(
                f"/invoices/{dated_id}", json=self._edit_payload(dated_line)
            )
            validated = test_client.post(f"/invoices/{invoice_id}/validate")
        self.assertEqual(blocked.status_code, status.HTTP_400_BAD_REQUEST, blocked.text)
        self.assertIn(
            f"{dated_folio.name} ({format_date(self.env, datetime.date(year, 1, 1))})",
            blocked.json()["detail"],
        )
        self.assertEqual(validated.status_code, status.HTTP_200_OK, validated.text)

    # ------------------------------------------------------------------
    # Price-excluded taxes safeguard — a setup error we refuse to invoice
    # ------------------------------------------------------------------
    def test_create_invoice_rejects_price_excluded_tax(self):
        self.sale_tax.price_include = False
        folio = self._confirmed_folio()
        line = self._room_line(folio)
        self.assertTrue(
            line.tax_ids and not any(t.price_include for t in line.tax_ids),
            "Test setup must leave the line with a price-excluded tax.",
        )
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = self._post_invoice(
                test_client,
                self._create_payload(line, customer_id=self.customer.id),
            )
        self.assertEqual(
            response.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, response.text
        )
        self.assertEqual(response.json()["type"], "/errors/taxes-price-excluded")

    def test_edit_invoice_rejects_price_excluded_tax(self):
        # The invoice is created while the tax is price-included (happy path);
        # flipping the tax afterwards makes the edit hit the guard, so nothing
        # is edited: the same folio line still references the now-excluded tax.
        folio = self._confirmed_folio()
        with self._create_test_client() as test_client:
            self._login(test_client)
            invoice_id, line = self._create_draft_invoice(test_client, folio, qty=2)
            self.sale_tax.price_include = False
            response = test_client.put(
                f"/invoices/{invoice_id}",
                json=self._edit_payload(line, quantity=1),
            )
        self.assertEqual(
            response.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, response.text
        )
        self.assertEqual(response.json()["type"], "/errors/taxes-price-excluded")
