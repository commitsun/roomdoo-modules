import io
import itertools
import json
import re
from contextlib import ExitStack, contextmanager
from datetime import datetime
from unittest.mock import patch
from urllib.parse import urlparse

import requests

from odoo import Command, fields
from odoo.tests import common
from odoo.tools.pdf import PdfFileWriter

# Shared by every fake so that InvoiceXpress ids never repeat in one database.
_IDS = itertools.count(91000)
# Where the fake publishes the PDF of its documents.
PDF_HOST = "fake.invoicexpress.test"

REASONS = {
    200: "OK",
    201: "Created",
    202: "Accepted",
    404: "Not Found",
    409: "Conflict",
    422: "Unprocessable Entity",
    429: "Too Many Requests",
    502: "Bad Gateway",
    503: "Service Unavailable",
}


class FakeResponse:
    def __init__(self, status_code=200, data=None, text=None, content=None):
        self.status_code = status_code
        self.reason = REASONS.get(status_code, "")
        self._data = data
        if text is None:
            text = "" if data is None else json.dumps(data)
        self.text = text
        self.content = content if content is not None else text.encode()

    def json(self):
        if self._data is not None:
            return self._data
        return json.loads(self.text)


class FakeInvoiceXpress:
    """In-memory InvoiceXpress, enough of the API v2 for the bridge.

    Totals are computed from the items (net unit price, quantity, discount,
    tax rate) and rounded once, plus ``total_offset`` to fake a difference.
    With ``rounding`` set, the documents also carry their base and taxes
    ("before_taxes", "taxes"), rounded line by line ("line") or on the sum of
    each rate ("document"), and the total is their sum. With
    ``chronological``, a document dated before the last one finalized of its
    type (its series) cannot be finalized, as the law requires.
    """

    series = "S"

    def __init__(self):
        self.reset()

    def reset(self):
        self.calls = []
        self.documents = {}
        self.clients = {}
        self.taxes = {}
        self.counters = {}
        self.failures = []
        self.total_offset = 0.0
        self.omit_total = False
        self.pdf_polls = {}
        self.pdf_pending_polls = 1
        # Refuse (409) a unique id used before, as a strict InvoiceXpress would.
        self.refuse_used_uids = False
        self.rounding = None
        self.chronological = False

    # -- test helpers ---------------------------------------------------------

    def clear_calls(self):
        """Forget the calls and pending failures, keep the documents."""
        self.calls = []
        self.failures = []

    def fail(self, verb, pattern, error, apply_first=False):
        """Make the next call matching verb and path pattern fail.

        ``error`` is an exception to raise or a FakeResponse to return. With
        ``apply_first`` the call takes effect in InvoiceXpress before the
        error reaches Odoo, like an answer lost on the way back.
        """
        self.failures.append(
            {
                "verb": verb,
                "pattern": re.compile(pattern),
                "error": error,
                "apply_first": apply_first,
            }
        )

    def doc_calls(self, verb=None, kind=None):
        """Calls on documents: kind is 'create', 'state:<state>' or 'get'."""
        result = []
        for call_verb, path, payload in self.calls:
            if verb and call_verb != verb:
                continue
            if re.fullmatch(r"\w+s\.json", path) and path not in (
                "clients.json",
                "taxes.json",
            ):
                call_kind = "create"
            elif path.endswith("/change-state.json"):
                call_kind = f"state:{payload['invoice']['state']}"
            elif re.fullmatch(r"\w+s/\d+\.json", path) and not path.startswith(
                ("clients/", "taxes/")
            ):
                call_kind = "get"
            else:
                continue
            if kind and call_kind != kind:
                continue
            result.append((call_verb, path, payload))
        return result

    def created_paths(self):
        return [path for _verb, path, _payload in self.doc_calls(kind="create")]

    # -- requests.request -----------------------------------------------------

    def request(self, verb, url, params=None, data=None, headers=None, timeout=None):
        parsed = urlparse(url)
        path = parsed.path.lstrip("/")
        if parsed.hostname == PDF_HOST:
            self.calls.append((verb, url, None))
            failure = self._pop_failure(verb, url)
            if failure:
                return self._failure_result(failure)
            document_id = int(path.split(".")[0])
            return FakeResponse(200, content=fake_pdf(self.pdf_width(document_id)))
        payload = json.loads(data) if data else None
        self.calls.append((verb, path, payload))
        failure = self._pop_failure(verb, path)
        if failure and not failure["apply_first"]:
            return self._failure_result(failure)
        response = self._dispatch(verb, path, payload, params or {})
        if failure:
            return self._failure_result(failure)
        return response

    def _pop_failure(self, verb, path):
        for failure in self.failures:
            if failure["verb"] == verb and failure["pattern"].search(path):
                self.failures.remove(failure)
                return failure
        return None

    def _failure_result(self, failure):
        if isinstance(failure["error"], Exception):
            raise failure["error"]
        return failure["error"]

    def _dispatch(self, verb, path, payload, params):
        if path == "clients.json" and verb == "POST":
            client_id = next(_IDS)
            self.clients[client_id] = payload["client"]
            return FakeResponse(201, {"client": {"id": client_id}})
        if path == "clients/find-by-code.json":
            for client_id, client in self.clients.items():
                if client["code"] == params.get("client_code"):
                    return FakeResponse(200, {"client": {"id": client_id}})
            return FakeResponse(404)
        if re.fullmatch(r"clients/\d+\.json", path):
            return FakeResponse(200, {"client": {}})
        if path == "taxes.json" and verb == "POST":
            tax_id = next(_IDS)
            self.taxes[tax_id] = payload["tax"]
            return FakeResponse(201, {"tax": {"id": tax_id}})
        if path == "taxes.json":
            return FakeResponse(
                200, {"taxes": [dict(tax, id=key) for key, tax in self.taxes.items()]}
            )
        match = re.fullmatch(r"api/pdf/(\d+)\.json", path)
        if match:
            return self._pdf(int(match.group(1)))
        match = re.fullmatch(r"(\w+)s\.json", path)
        if match and verb == "POST":
            return self._create(match.group(1), payload)
        match = re.fullmatch(r"(\w+)s/(\d+)/change-state\.json", path)
        if match:
            return self._change_state(
                match.group(1), int(match.group(2)), payload["invoice"]["state"]
            )
        match = re.fullmatch(r"(\w+)s/(\d+)/email-document\.json", path)
        if match:
            return FakeResponse(200, {})
        match = re.fullmatch(r"(\w+)s/(\d+)\.json", path)
        if match and verb == "GET":
            document = self.documents.get(int(match.group(2)))
            if not document or document["type"] != match.group(1):
                return FakeResponse(404)
            return FakeResponse(200, {document["type"]: self._view(document)})
        return FakeResponse(404)

    def _create(self, doctype, payload):
        uid = payload.get("proprietary_uid")
        if self.refuse_used_uids and any(
            document["payload"].get("proprietary_uid") == uid
            for document in self.documents.values()
        ):
            return FakeResponse(409, {"errors": [{"error": "Duplicated uid"}]})
        items = payload["invoice"]["items"]
        for item in items:
            if (
                item["unit_price"] < 0
                or item["quantity"] < 0
                or not 0 <= item.get("discount", 0) <= 100
            ):
                return FakeResponse(422, {"errors": [{"error": "Invalid item"}]})
        total = 0.0
        lines = []
        for item in items:
            net = (
                item["unit_price"]
                * item["quantity"]
                * (1 - item.get("discount", 0) / 100.0)
            )
            rate = item["tax"]["value"]
            total += net * (1 + rate / 100.0)
            lines.append((net, rate))
        document_id = next(_IDS)
        document = {
            "id": document_id,
            "type": doctype,
            "status": "draft",
            "total": round(total + self.total_offset, 2),
            "number": None,
            "payload": payload,
        }
        if self.rounding == "line":
            before_taxes = sum(round(net, 2) for net, _rate in lines)
            taxes = sum(round(net * rate / 100.0, 2) for net, rate in lines)
        elif self.rounding == "document":
            before_taxes = round(sum(net for net, _rate in lines), 2)
            taxes = sum(
                round(
                    sum(net for net, line_rate in lines if line_rate == rate)
                    * rate
                    / 100.0,
                    2,
                )
                for rate in {rate for _net, rate in lines}
            )
        if self.rounding:
            document["before_taxes"] = round(before_taxes, 2)
            document["taxes"] = round(taxes, 2)
            document["total"] = round(before_taxes + taxes + self.total_offset, 2)
        self.documents[document_id] = document
        return FakeResponse(201, {doctype: self._view(self.documents[document_id])})

    def _change_state(self, doctype, document_id, state):
        document = self.documents.get(document_id)
        if not document or document["type"] != doctype:
            return FakeResponse(404)
        status = document["status"]
        if state == "finalized" and status == "draft" and self._before_last(document):
            return FakeResponse(
                422,
                {
                    "errors": [
                        {
                            "error": "The date of the document is earlier than "
                            "the date of the last document of the series."
                        }
                    ]
                },
            )
        if state == "finalized" and status == "draft":
            counter = self.counters.get(doctype, 0) + 1
            self.counters[doctype] = counter
            document["number"] = counter
            document["status"] = "settled" if doctype == "invoice_receipt" else "final"
        elif state == "deleted" and status == "draft":
            document["status"] = "deleted"
        elif state == "settled" and status == "final":
            document["status"] = "settled"
        elif state == "canceled" and status in ("final", "settled"):
            document["status"] = "canceled"
        else:
            return FakeResponse(
                422,
                {
                    "errors": [
                        {
                            "error": f"State transition from {status} to "
                            f"{state} is not allowed."
                        }
                    ]
                },
            )
        return FakeResponse(200, {doctype: self._view(document)})

    def _before_last(self, document):
        if not self.chronological:
            return False

        def date_of(doc):
            return datetime.strptime(doc["payload"]["invoice"]["date"], "%d/%m/%Y")

        finalized = [
            date_of(other)
            for other in self.documents.values()
            if other["type"] == document["type"] and other["number"]
        ]
        return bool(finalized) and date_of(document) < max(finalized)

    def _view(self, document):
        view = {
            "id": document["id"],
            "status": document["status"],
            "permalink": f"https://fake.invoicexpress.test/documents/{document['id']}",
        }
        if not self.omit_total:
            view["total"] = document["total"]
            for key in ("before_taxes", "taxes"):
                if key in document:
                    view[key] = document[key]
        if document["number"]:
            view["sequence_number"] = f"{document['number']}/{self.series}"
            view["inverted_sequence_number"] = f"{self.series}/{document['number']}"
        return view

    def _pdf(self, document_id):
        """202 while the PDF is being generated, then its URL."""
        if document_id not in self.documents:
            return FakeResponse(404)
        polls = self.pdf_polls.get(document_id, 0)
        self.pdf_polls[document_id] = polls + 1
        if polls < self.pdf_pending_polls:
            return FakeResponse(202, {})
        return FakeResponse(
            200, {"output": {"pdfUrl": f"https://{PDF_HOST}/{document_id}.pdf"}}
        )

    @staticmethod
    def pdf_width(document_id):
        """Width of the page of the fake PDF of a document, to recognise it."""
        return document_id % 1000 + 100

    def pdf_calls(self):
        return [
            path
            for _verb, path, _payload in self.calls
            if path.startswith("api/pdf/") or PDF_HOST in path
        ]


def fake_pdf(width):
    """One blank page whose width tells where it comes from."""
    writer = PdfFileWriter()
    writer.addBlankPage(width=width, height=100)
    stream = io.BytesIO()
    writer.write(stream)
    return stream.getvalue()


class InvoicexpressBridgeCase(common.TransactionCase):
    """Main company configured for InvoiceXpress, with a fake API.

    The main company is used on purpose: the bridge registers documents from
    its own transaction, which needs a committed company row.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.fake = FakeInvoiceXpress()
        patcher = patch.object(requests, "request", side_effect=cls.fake.request)
        cls.mock_request = patcher.start()
        cls.addClassCleanup(patcher.stop)

        cls.company = cls.env.ref("base.main_company")
        cls.env = cls.env(
            context=dict(cls.env.context, allowed_company_ids=[cls.company.id])
        )
        cls.company.write(
            {
                "country_id": cls.env.ref("base.pt").id,
                "invoicexpress_account_name": "test-account",
                "invoicexpress_api_key": "SECRETKEY",
                "invoicexpress_template_id": False,
                "check_min_partner_data_invoice": False,
            }
        )
        cls.currency = cls.company.currency_id
        cls.income_account = cls.env["account.account"].search(
            [("company_id", "=", cls.company.id), ("account_type", "=", "income")],
            limit=1,
        )
        cls.iva6 = cls._create_tax("IVA6 test", 6.0)
        cls.iva13 = cls._create_tax("IVA13 test", 13.0)
        cls.iva23 = cls._create_tax("IVA23 test", 23.0)

        Journal = cls.env["account.journal"]
        cls.journal_ft = Journal.create(
            {
                "name": "Test invoices",
                "code": "TXFT",
                "type": "sale",
                "company_id": cls.company.id,
                "default_account_id": cls.income_account.id,
                "refund_sequence": True,
                "invoicexpress_doc_type": "invoice",
                "invoicexpress_receipt_if_paid": True,
            }
        )
        cls.journal_fs = Journal.create(
            {
                "name": "Test simplified invoices",
                "code": "TXFS",
                "type": "sale",
                "company_id": cls.company.id,
                "default_account_id": cls.income_account.id,
                "refund_sequence": True,
                "is_simplified_invoice": True,
                "invoicexpress_doc_type": "simplified_invoice",
            }
        )
        # Other sale journals of the company must declare a document type
        # once InvoiceXpress is enabled (l10n_pt_account_invoicexpress).
        Journal.search(
            [
                ("company_id", "=", cls.company.id),
                ("type", "=", "sale"),
                ("invoicexpress_doc_type", "=", False),
            ]
        ).write({"invoicexpress_doc_type": "none"})
        cls.bank_journal = Journal.search(
            [("company_id", "=", cls.company.id), ("type", "=", "bank")], limit=1
        )

        Product = cls.env["product.product"]
        cls.product_surf = Product.create(
            {
                "name": "Surf lesson",
                "type": "service",
                "list_price": 45.0,
                "taxes_id": [Command.set(cls.iva23.ids)],
            }
        )
        cls.product_night = Product.create(
            {
                "name": "Night",
                "type": "service",
                "list_price": 45.0,
                "taxes_id": [Command.set(cls.iva6.ids)],
            }
        )
        cls.product_meal = Product.create(
            {
                "name": "Meal",
                "type": "service",
                "list_price": 12.0,
                "taxes_id": [Command.set(cls.iva13.ids)],
            }
        )

        Partner = cls.env["res.partner"]
        cls.partner_pt = Partner.create(
            {
                "name": "Cliente Teste",
                "country_id": cls.env.ref("base.pt").id,
                "vat": "PT123456789",
                "city": "Lisboa",
                "zip": "1000-001",
                "street": "Rua Teste 1",
            }
        )
        cls.partner_es = Partner.create(
            {
                "name": "Cliente Prueba",
                "country_id": cls.env.ref("base.es").id,
                "vat": "ES12345678Z",
                "city": "Madrid",
                "zip": "28001",
                "street": "Calle Prueba 1",
            }
        )
        cls.partner_anonymous = cls.env.ref("pms.various_pms_partner")

    @classmethod
    def _create_tax(cls, name, amount):
        return cls.env["account.tax"].create(
            {
                "name": name,
                "amount": amount,
                "amount_type": "percent",
                "type_tax_use": "sale",
                "price_include": True,
                "company_id": cls.company.id,
            }
        )

    def setUp(self):
        super().setUp()
        self.fake.reset()
        with self.env.registry.cursor() as cr:
            cr.execute(
                "SELECT COALESCE(MAX(id), 0) FROM account_invoicexpress_document"
            )
            self._registry_floor = cr.fetchone()[0]
        self.addCleanup(self._clean_registry)

    def _clean_registry(self):
        # The registry is committed from its own cursor: the test rollback
        # does not undo it, nor the alerts of the accounting managers.
        with self.env.registry.cursor() as cr:
            for table, model_column in (
                ("mail_activity", "res_model"),
                ("mail_message", "model"),
                ("mail_followers", "res_model"),
            ):
                cr.execute(
                    f"""
                    DELETE FROM {table}
                     WHERE {model_column} = 'account.invoicexpress.document'
                       AND res_id > %s
                    """,
                    (self._registry_floor,),
                )
            cr.execute(
                "DELETE FROM account_invoicexpress_document WHERE id > %s",
                (self._registry_floor,),
            )

    def assertRaisesRegex(self, expected_exception, expected_regex, *args, **kwargs):
        """Like assertRaises in Odoo: what the failed call did is rolled back.

        The application rolls back a failed validation; the standard
        assertRaisesRegex would keep its half-done changes in the test.
        """
        if args:
            return super().assertRaisesRegex(
                expected_exception, expected_regex, *args, **kwargs
            )
        return self._assert_raises_regex_rollback(
            expected_exception, expected_regex, **kwargs
        )

    @contextmanager
    def _assert_raises_regex_rollback(self, exception, regex, msg=None):
        with ExitStack() as init:
            init.enter_context(self.env.cr.savepoint())
            with ExitStack() as inner:
                context = inner.enter_context(
                    super().assertRaisesRegex(exception, regex, msg=msg)
                )
                # The savepoint is rolled back before the exception is checked.
                inner.push(init.pop_all())
                yield context

    # -- helpers --------------------------------------------------------------

    def _registry_rows(self):
        with self.env.registry.cursor() as cr:
            cr.execute(
                """
                SELECT id, move_id, invoicexpress_id, state, doc_type, fingerprint,
                       proprietary_uid, note
                  FROM account_invoicexpress_document
                 WHERE id > %s ORDER BY id
                """,
                (self._registry_floor,),
            )
            return cr.dictfetchall()

    def _invoice(
        self,
        lines,
        journal=None,
        partner=None,
        move_type="out_invoice",
        invoice_date=None,
    ):
        """Draft invoice; lines are (product, quantity, price_unit[, discount])."""
        line_vals = []
        for line in lines:
            product, quantity, price_unit = line[:3]
            discount = line[3] if len(line) > 3 else 0.0
            line_vals.append(
                Command.create(
                    {
                        "product_id": product.id,
                        "quantity": quantity,
                        "price_unit": price_unit,
                        "discount": discount,
                        "tax_ids": [Command.set(product.taxes_id.ids)],
                    }
                )
            )
        return self.env["account.move"].create(
            {
                "move_type": move_type,
                "partner_id": (partner or self.partner_pt).id,
                "journal_id": (journal or self.journal_ft).id,
                "invoice_date": invoice_date
                or fields.Date.context_today(self.env.user),
                "invoice_line_ids": line_vals,
            }
        )

    def _pay(self, invoice, amount=None):
        """Register a payment for a posted invoice (reconciled at once)."""
        wizard = (
            self.env["account.payment.register"]
            .with_context(active_model="account.move", active_ids=invoice.ids)
            .create(
                {
                    "journal_id": self.bank_journal.id,
                    "amount": amount if amount is not None else invoice.amount_residual,
                }
            )
        )
        wizard.action_create_payments()

    def _document(self, invoice):
        return self.fake.documents[int(invoice.invoicexpress_id)]

    def _reception_user(self, login="reception_ix_test"):
        """Invoicing user of the property, without administration rights."""
        main_property = self.env.ref("pms.main_pms_property")
        return self.env["res.users"].create(
            {
                "name": "Reception IX test",
                "login": login,
                "company_id": self.company.id,
                "company_ids": [Command.set(self.company.ids)],
                "pms_property_ids": [Command.set(main_property.ids)],
                "pms_property_id": main_property.id,
                "groups_id": [
                    Command.set(
                        [
                            self.env.ref("base.group_user").id,
                            self.env.ref("account.group_account_invoice").id,
                            self.env.ref("pms.group_pms_user").id,
                        ]
                    )
                ],
            }
        )
