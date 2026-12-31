import hashlib
import json
import logging
import re
import time

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_repr, float_round
from odoo.tools.misc import format_date

from .account_invoicexpress import InvoiceXpressNoAnswer

_logger = logging.getLogger(__name__)

# While set, l10n_pt_account_invoicexpress does not create the document inside
# _post: the bridge creates it afterwards, once the folio payments have been
# reconciled (see AccountMove._post).
DEFER_CTX = "pms_ix_defer_document"
# Decimals of the unit price sent to InvoiceXpress (its answers carry 4).
UNIT_PRICE_DIGITS_PARAM = "pms_l10n_pt_account_invoicexpress.unit_price_digits"
DEFAULT_UNIT_PRICE_DIGITS = 4
# InvoiceXpress document statuses.
IX_DRAFT = "draft"
IX_VOID_STATES = ("canceled", "deleted")
# Document types that may replace each other when a certified document of the
# other one is found on a retry: the content is the same, only the receipt
# part differs.
IX_INVOICE_TYPES = ("invoice", "invoice_receipt")
# Document types that certify a sale: one of them for the same content issued
# twice is the same sale certified twice (see _pms_ix_check_twins).
IX_SALE_TYPES = ("invoice", "invoice_receipt", "simplified_invoice")
# Description of the attachment that keeps the PDF of InvoiceXpress.
IX_PDF_DESCRIPTION = "InvoiceXpress PDF"
# Requests for the PDF while InvoiceXpress answers 202 (still generating it).
IX_PDF_POLLS = 5
# PDFs downloaded from InvoiceXpress in one print at most: each one takes two
# requests or more, and InvoiceXpress allows 100 per minute and account.
PDF_DOWNLOADS_PARAM = "pms_l10n_pt_account_invoicexpress.pdf_downloads_per_request"
DEFAULT_PDF_DOWNLOADS = 20
# Name held by the invoices of a batch until InvoiceXpress numbers them.
IX_PENDING_NAME = "IX-PENDING/"
# Customer data printed on the document (see _pms_ix_content).
IX_CUSTOMER_KEYS = (
    "code",
    "name",
    "fiscal_id",
    "country",
    "address",
    "postal_code",
    "city",
)


class AccountMove(models.Model):
    _inherit = "account.move"

    # Looked up when a document of the registry is checked (orphans, twins).
    invoicexpress_id = fields.Char(index="btree_not_null")
    invoicexpress_account = fields.Char(
        string="InvoiceXpress account",
        copy=False,
        readonly=True,
        help="Account of InvoiceXpress that certified the invoice: its document "
        "is only handled in that account.",
    )

    # -------------------------------------------------------------------------
    # Posting
    # -------------------------------------------------------------------------

    def _post(self, soft=True):
        """Certify the invoices once the folio payments are reconciled.

        This module sits above both l10n_pt_account_invoicexpress and
        pms_autoreconcile_folio_payments in the inheritance chain: the
        document is created here, after both of them, so that the paid state
        is known (invoice-receipt or invoice). The checks that do not need
        InvoiceXpress run before anything is posted or sent.
        """
        to_certify = self.filtered(lambda move: move._pms_ix_must_certify())
        to_certify._pms_ix_check_lines()
        to_certify._pms_ix_check_amounts()
        posted = super(AccountMove, self.with_context(**{DEFER_CTX: True}))._post(
            soft=soft
        )
        posted = posted.with_env(self.env)
        # Same order as the names given by _post.
        to_certify = posted.filtered(lambda move: move._pms_ix_must_certify()).sorted(
            lambda move: (move.date, move.ref or "", move.id)
        )
        if len(to_certify) > 1:
            to_certify._pms_ix_hold_names()
        for move in to_certify:
            move._pms_ix_certify()
        return posted

    def _pms_ix_hold_names(self):
        """Give every invoice of a batch its own name until it is certified.

        _post names a batch from the last number of each journal, before
        InvoiceXpress numbers it. When the series of InvoiceXpress is ahead of
        the journal (two journals share the credit note series, or documents
        were issued elsewhere), the number of one invoice is the name still
        held by the next invoice of the batch, and the unique name index
        refuses it after the first one was certified. The invoices are
        posted together all the same: the folio payments are matched with
        the whole batch, as without InvoiceXpress.
        """
        for move in self:
            placeholder = f"{IX_PENDING_NAME}{move.id}"
            vals = {"name": placeholder}
            if move.payment_reference == move.name:
                vals["payment_reference"] = placeholder
            move.write(vals)
        # In the database before any number comes back: the unique index is
        # checked statement by statement, in the order the ORM flushes them.
        self.flush_recordset()

    def _pms_ix_current_account(self):
        """Account of InvoiceXpress the company uses now, normalized."""
        self.ensure_one()
        account = self.company_id.sudo().invoicexpress_account_name or ""
        return account.strip().lower()

    def _pms_ix_check_account(self):
        """Refuse to handle a document certified in another account.

        A company that moves from a test account to the real one (or between
        real accounts) keeps the documents certified in the old one: their
        PDF, email or credit notes must never be asked to the new account,
        which does not have them (or has another document with that id).
        """
        for move in self.filtered("invoicexpress_id"):
            account = move.invoicexpress_account
            current = move._pms_ix_current_account()
            if account and account != current:
                raise UserError(
                    _(
                        "%(invoice)s was certified in the InvoiceXpress account "
                        "%(account)s, and the company now uses %(current)s. Its "
                        "document (PDF, email, credit notes) can only be handled in "
                        "the account that certified it: contact support.",
                        invoice=move.display_name,
                        account=account,
                        current=current or "-",
                    )
                )

    def _pms_ix_must_certify(self):
        self.ensure_one()
        return bool(self.can_invoicexpress and not self.invoicexpress_id)

    def _pms_ix_certify(self):
        self.ensure_one()
        self._pms_ix_apply_receipt_rule()
        self._check_invoicexpress_doctype_config()
        self._pms_ix_create_document()
        self._pms_ix_send_email()

    def _pms_ix_apply_receipt_rule(self):
        """Invoice-receipt (FR) when the invoice is already paid, else invoice."""
        self.ensure_one()
        journal = self.journal_id
        if (
            self.move_type != "out_invoice"
            or journal.invoicexpress_doc_type != "invoice"
            or not journal.invoicexpress_receipt_if_paid
        ):
            return
        paid = self.payment_state in ("paid", "in_payment")
        self.invoicexpress_doc_type = "invoice_receipt" if paid else "invoice"

    # -------------------------------------------------------------------------
    # Checks made before calling InvoiceXpress
    # -------------------------------------------------------------------------

    def _pms_ix_invoice_lines(self):
        self.ensure_one()
        return self.invoice_line_ids.filtered(
            lambda line: line.display_type not in ("line_section", "line_note")
        )

    def _pms_ix_check_lines(self):
        """InvoiceXpress rejects negative prices and quantities, and discounts
        outside 0-100: say so before anything is sent."""
        for move in self:
            wrong = move._pms_ix_invoice_lines().filtered(
                lambda line: (
                    line.price_unit < 0
                    or line.quantity < 0
                    or not 0 <= line.discount <= 100
                )
            )
            if wrong:
                raise UserError(
                    _(
                        "%(invoice)s cannot be certified by InvoiceXpress: it "
                        "does not accept lines with a negative price or quantity, "
                        "or with a discount outside 0-100%%.\n%(lines)s\n"
                        "Remove those lines (for example, invoice the full amount "
                        "and record the difference outside the invoice).",
                        invoice=move.display_name,
                        lines="\n".join(f"- {line.name}" for line in wrong),
                    )
                )

    def _pms_ix_unit_price_digits(self):
        value = (
            self.env["ir.config_parameter"].sudo().get_param(UNIT_PRICE_DIGITS_PARAM)
        )
        try:
            return int(value) if value else DEFAULT_UNIT_PRICE_DIGITS
        except ValueError:
            return DEFAULT_UNIT_PRICE_DIGITS

    def _pms_ix_round_unit_price(self, price):
        digits = self._pms_ix_unit_price_digits()
        return float(float_repr(float_round(price, precision_digits=digits), digits))

    def _pms_ix_expected_total(self):
        """Total InvoiceXpress would compute for this invoice, in its currency.

        Same items as _prepare_invoicexpress_lines (net unit price rounded as
        sent, quantity, discount, the rate of the first tax), rounded once at
        the end. The total InvoiceXpress returns is checked again before the
        document is finalized.
        """
        self.ensure_one()
        total = 0.0
        for line in self._pms_ix_invoice_lines():
            unit_price = self._pms_ix_round_unit_price(
                line._get_invoicexpress_price_unit()
            )
            rate = line.tax_ids[:1].amount or 0.0
            net = unit_price * line.quantity * (1 - (line.discount or 0.0) / 100.0)
            total += net * (1 + rate / 100.0)
        return self.currency_id.round(total)

    def _pms_ix_check_amounts(self):
        for move in self:
            expected = move._pms_ix_expected_total()
            if move.currency_id.compare_amounts(expected, move.amount_total):
                raise UserError(
                    _(
                        "%(invoice)s cannot be certified by InvoiceXpress: its "
                        "total would be %(ix_total)s instead of %(total)s. "
                        "Nothing was sent. Check the taxes of the lines (one tax per "
                        "line) and their discounts, or contact support.",
                        invoice=move.display_name,
                        ix_total=float_repr(expected, 2),
                        total=float_repr(move.amount_total, 2),
                    )
                )

    def _pms_ix_total_error(self, values, certified=False):
        """Message when the amounts of an InvoiceXpress document are not ours.

        ``certified`` when the document is already certified (found on a
        retry): it is then neither finalized nor linked, which the message
        says instead of telling that it was not finalized.

        The total, and the base and taxes when InvoiceXpress gives them: with
        the same total, they still differ when InvoiceXpress does not round
        the taxes as the company does (line by line by default), and the VAT
        it declares would not be the VAT in the accounting. An answer without
        a total leaves the check made before calling InvoiceXpress
        (_pms_ix_check_amounts) as the only one.
        """
        self.ensure_one()
        currency = self.company_currency_id
        total = abs(self.amount_total_signed)
        try:
            ix_total = float(values.get("total"))
        except (TypeError, ValueError):
            _logger.warning(
                "InvoiceXpress returned no total for %s: not checked",
                self.display_name,
            )
            return False
        difference = False
        if currency.compare_amounts(ix_total, total):
            difference = _(
                "InvoiceXpress computed a total of %(ix_total)s for %(invoice)s, "
                "whose total is %(total)s.",
                ix_total=float_repr(ix_total, 2),
                invoice=self.display_name,
                total=float_repr(total, 2),
            )
        else:
            try:
                ix_base = float(values.get("before_taxes"))
                ix_taxes = float(values.get("taxes"))
            except (TypeError, ValueError):
                return False
            base = abs(self.amount_untaxed_signed)
            taxes = abs(self.amount_tax_signed)
            if currency.compare_amounts(ix_base, base) or currency.compare_amounts(
                ix_taxes, taxes
            ):
                difference = _(
                    "InvoiceXpress computed a base of %(ix_base)s and taxes of "
                    "%(ix_taxes)s for %(invoice)s, whose base is %(base)s and "
                    "taxes %(taxes)s: the same total, but InvoiceXpress rounds the "
                    "taxes another way, and the VAT declared would not be the VAT "
                    "in the accounting. The rounding of taxes of the company has "
                    "to match the one of InvoiceXpress.",
                    ix_base=float_repr(ix_base, 2),
                    ix_taxes=float_repr(ix_taxes, 2),
                    invoice=self.display_name,
                    base=float_repr(base, 2),
                    taxes=float_repr(taxes, 2),
                )
        if not difference:
            return False
        if certified:
            outcome = _(
                "That document is already certified in InvoiceXpress: it was not "
                "linked to the invoice. Contact support."
            )
        else:
            outcome = _("The document was not finalized. Contact support.")
        return f"{difference}\n{outcome}"

    # -------------------------------------------------------------------------
    # Payload
    # -------------------------------------------------------------------------

    def _prepare_invoicexpress_lines(self):
        items = super()._prepare_invoicexpress_lines()
        for item in items:
            item["unit_price"] = self._pms_ix_round_unit_price(item["unit_price"])
        return items

    def _prepare_invoicexpress_vals(self):
        vals = super()._prepare_invoicexpress_vals()
        vals["proprietary_uid"] = self._pms_ix_proprietary_uid()
        return vals

    def _pms_ix_proprietary_uid(self, attempt=1):
        """Unique id sent to InvoiceXpress by an attempt to certify the invoice.

        Database and invoice id instead of the random id of the original, so
        that a document can be traced back to its invoice. From the second
        attempt on, the number of the attempt too: an attempt whose answer was
        lost may have left a draft with its id in InvoiceXpress, which may
        refuse the id from then on (see account.invoicexpress.document). Never
        longer than the random id (36 characters) for up to 999 attempts.
        """
        self.ensure_one()
        db_uuid = self.env["ir.config_parameter"].sudo().get_param("database.uuid")
        db_part = re.sub(r"[^0-9a-z]", "", (db_uuid or "").lower())[:16]
        unique_id = f"ODOO{db_part}{self.id:012d}"
        return f"{unique_id}R{attempt}" if attempt > 1 else unique_id

    def _pms_ix_fingerprint(self, payload):
        """Hash of what makes the legal content of the document.

        Two attempts with the same fingerprint would certify the same thing:
        a document registered by a failed attempt can then be finalized or
        linked instead of creating another one. The document type is compared
        apart (see _pms_ix_resume).
        """
        self.ensure_one()
        invoice = payload.get("invoice") or {}
        data = dict(
            self._pms_ix_content(payload),
            date=invoice.get("date"),
            due_date=invoice.get("due_date"),
        )
        content = json.dumps(data, sort_keys=True, default=str)
        return hashlib.sha256(content.encode()).hexdigest()

    def _pms_ix_content_fingerprint(self, payload):
        """Hash of the content without the dates (see _pms_ix_check_twins)."""
        self.ensure_one()
        content = json.dumps(self._pms_ix_content(payload), sort_keys=True, default=str)
        return hashlib.sha256(content.encode()).hexdigest()

    def _pms_ix_content(self, payload):
        """Legal content of the document, its dates apart.

        The payload only names the customer: InvoiceXpress takes the rest of
        the customer data (tax id, address) from its client record, which
        every attempt updates. A document certified for the old data must
        never be linked to an invoice whose customer was corrected since.
        """
        self.ensure_one()
        invoice = payload.get("invoice") or {}
        customer = self.sudo()._get_invoicexpress_partner()
        customer_vals = customer._prepare_invoicexpress_vals()
        return {
            "company": self.company_id.id,
            "client": {key: customer_vals.get(key) for key in IX_CUSTOMER_KEYS},
            "items": invoice.get("items"),
            "owner": invoice.get("owner_invoice_id"),
            "tax_exemption": invoice.get("tax_exemption"),
            "currency": invoice.get("currency_code"),
            "reference": invoice.get("reference"),
            "observations": invoice.get("observations"),
        }

    # -------------------------------------------------------------------------
    # Document in InvoiceXpress
    # -------------------------------------------------------------------------

    def _pms_ix_create_document(self):
        """Certify the invoice, resuming a document registered before if any.

        Every document created or finalized is registered at once in its own
        transaction (account.invoicexpress.document), which survives a
        rollback of this one. A retry finalizes or links the registered
        document and never creates a second one for the same content.
        """
        self.ensure_one()
        if not self.invoicexpress_doc_type:
            raise UserError(
                _(
                    "%s has no InvoiceXpress document type.",
                    self.display_name,
                )
            )
        if self.invoicexpress_doc_type in ("credit_note", "debit_note"):
            # It refers to the document of the original invoice.
            self.reversed_entry_id._pms_ix_check_account()
        # The customer and the taxes are created in InvoiceXpress on the way and
        # their ids written back: a receptionist may not write taxes.
        payload = self.sudo()._prepare_invoicexpress_vals()
        fingerprint = self._pms_ix_fingerprint(payload)
        registry = self.env["account.invoicexpress.document"]
        entry = registry._ix_get_resumable(self, fingerprint)
        result = entry and self._pms_ix_resume(entry, fingerprint)
        if not result:
            content_fingerprint = self._pms_ix_content_fingerprint(payload)
            self._pms_ix_check_twins(content_fingerprint)
            result = self._pms_ix_create_and_finalize(
                payload, fingerprint, content_fingerprint
            )
        ix_id, values = result
        self._pms_ix_link(ix_id, values)

    def _pms_ix_check_twins(self, content_fingerprint):
        """Refuse to certify a sale already certified for a lost invoice.

        When the validation fails after the certification (a later step of
        the same request), the invoice is rolled back or stays in draft while
        its document is legal in InvoiceXpress. Validated again the same day,
        the invoice gets that document; another day, its date and so its
        fingerprint differ, and a second document would be issued for the
        same sale. A document cancelled in InvoiceXpress no longer counts.
        """
        self.ensure_one()
        registry = self.env["account.invoicexpress.document"]
        doctype = self.invoicexpress_doc_type
        doc_types = IX_SALE_TYPES if doctype in IX_SALE_TYPES else (doctype,)
        twins = registry._ix_unlinked_twins(self, content_fingerprint, doc_types)
        for twin in twins:
            values = self._pms_ix_get_document(
                twin["doc_type"], twin["invoicexpress_id"]
            )
            status = values.get("status") if values else None
            if values is None or status in IX_VOID_STATES:
                if status:
                    note = _("Status in InvoiceXpress: %s", status)
                else:
                    note = _("Not found in InvoiceXpress.")
                registry._ix_update_safe(
                    twin["id"], {"state": "discarded", "note": note}
                )
                continue
            if status == IX_DRAFT:
                # Not a legal document: the retry of its own invoice resumes
                # or discards it.
                continue
            number = (
                values.get("inverted_sequence_number")
                or twin["invoicexpress_number"]
                or twin["invoicexpress_id"]
            )
            if twin["state"] != "finalized":
                # Certified, but the answer was lost.
                registry._ix_update_safe(
                    twin["id"], {"state": "finalized", "invoicexpress_number": number}
                )
            date = format_date(self.env, twin["document_date"])
            if twin["other"]:
                raise UserError(
                    _(
                        "InvoiceXpress already certified document %(number)s of "
                        "%(date)s, with the same customer and lines as %(invoice)s, "
                        "for %(other)s, whose validation failed afterwards. Nothing "
                        "was sent, so as not to certify the same sale twice. If it "
                        "is the same sale, validate %(other)s again instead of this "
                        "invoice: it gets that document. Otherwise validate "
                        "%(other)s first, or ask accounting to cancel document "
                        "%(number)s in InvoiceXpress.",
                        number=number,
                        date=date,
                        invoice=self.display_name,
                        other=twin["other"].display_name,
                    )
                )
            raise UserError(
                _(
                    "InvoiceXpress already certified document %(number)s of "
                    "%(date)s, with the same customer and lines as %(invoice)s, for "
                    "an invoice whose validation failed afterwards and that no "
                    "longer exists in Odoo. Nothing was sent, so as not to certify "
                    "the same sale twice. If it is the same sale, set the invoice "
                    "date to %(date)s and validate again: that document is linked "
                    "to this invoice. Otherwise invoice that sale again first, "
                    "dated %(date)s, or ask accounting to cancel document "
                    "%(number)s in InvoiceXpress.",
                    number=number,
                    date=date,
                    invoice=self.display_name,
                )
            )

    def _pms_ix_create_and_finalize(self, payload, fingerprint, content_fingerprint):
        """Create the document as a draft, check it and finalize it.

        The attempt is registered before anything is sent: a second attempt
        for the same invoice at the same time is refused, and the next one
        sends another unique id whatever happened to this one.
        """
        self.ensure_one()
        api = self.env["account.invoicexpress"]
        registry = self.env["account.invoicexpress.document"]
        doctype = self.invoicexpress_doc_type
        entry_id, unique_id = registry._ix_start(self, fingerprint, content_fingerprint)
        payload = dict(payload, proprietary_uid=unique_id)
        try:
            response = api.call(
                self.company_id,
                f"{doctype}s.json",
                "POST",
                payload=payload,
                raise_errors=False,
            )
        except Exception as error:
            lost = isinstance(error, InvoiceXpressNoAnswer) or not isinstance(
                error, UserError
            )
            note = str(error.args[0]) if error.args else repr(error)
            if lost:
                note = "\n".join(
                    [
                        api._hide_api_key(note),
                        _(
                            "No answer: a draft with the unique id %s may have "
                            "been left in InvoiceXpress. It is not a legal document "
                            "and can be deleted.",
                            unique_id,
                        ),
                    ]
                )
            registry._ix_update_safe(entry_id, {"state": "discarded", "note": note})
            if isinstance(error, InvoiceXpressNoAnswer):
                # At most a draft was created: a draft is not a legal document.
                raise UserError(
                    _("The invoice was not validated: %s", error.args[0])
                ) from None
            raise
        if response.status_code not in (200, 201):
            detail = api._get_error_detail(response)
            registry._ix_update_safe(
                entry_id,
                {
                    "state": "discarded",
                    "note": f"HTTP {response.status_code}: {detail}",
                },
            )
            if response.status_code == 409:
                raise UserError(
                    _(
                        "InvoiceXpress refused the document of %(invoice)s because "
                        "its unique id %(unique_id)s was already used (by an attempt "
                        "whose answer was lost, or by a copy of this database). "
                        "Nothing was certified: try again, the next attempt sends "
                        "another unique id.",
                        invoice=self.display_name,
                        unique_id=unique_id,
                    )
                )
            api._check_http_status(response)
        values = self._pms_ix_response_values(response, doctype)
        if not values.get("id"):
            registry._ix_update_safe(
                entry_id,
                {
                    "state": "discarded",
                    "note": _(
                        "The answer of InvoiceXpress had no document id: a draft "
                        "with the unique id %s may have been left there.",
                        unique_id,
                    ),
                },
            )
            raise UserError(
                _("Something went wrong: the InvoiceXpress response looks empty.")
            )
        ix_id = str(values["id"])
        if not registry._ix_created(entry_id, ix_id, values):
            self._pms_ix_delete_draft(doctype, ix_id)
            raise UserError(
                _(
                    "The InvoiceXpress document of %s could not be registered, "
                    "so it was not finalized. Try again.",
                    self.display_name,
                )
            )
        if values.get("total") in (None, ""):
            values = self._pms_ix_get_document(doctype, ix_id) or values
        total_error = self._pms_ix_total_error(values)
        if total_error:
            self._pms_ix_discard(entry_id, doctype, ix_id, total_error)
            raise UserError(total_error)
        return ix_id, self._pms_ix_finalize(entry_id, doctype, ix_id)

    def _pms_ix_finalize(self, entry_id, doctype, ix_id):
        """Finalize a draft document: from here on it is a legal document."""
        self.ensure_one()
        api = self.env["account.invoicexpress"]
        try:
            response = api.call(
                self.company_id,
                f"{doctype}s/{ix_id}/change-state.json",
                "PUT",
                payload={"invoice": {"state": "finalized"}},
                raise_errors=False,
            )
        except InvoiceXpressNoAnswer as error:
            raise UserError(
                _(
                    "It is not known whether InvoiceXpress certified the invoice: "
                    "%s\nTry again without changing the invoice: if it was "
                    "certified, that document is linked to the invoice instead of "
                    "issuing another one.",
                    error.args[0],
                )
            ) from None
        if response.status_code not in (200, 201):
            # Refused (a date before the last document of the series, for
            # instance): nothing was certified, and the draft is of no use.
            # The request limit and server errors were raised by call(): the
            # draft is kept for the next attempt.
            detail = api._get_error_detail(response)
            self._pms_ix_discard(
                entry_id, doctype, ix_id, f"HTTP {response.status_code}: {detail}"
            )
            raise UserError(
                _(
                    "InvoiceXpress refused to certify %(invoice)s (HTTP %(status)s): "
                    "%(detail)s\nNothing was certified: correct what it says (a date "
                    "before the last document of the series, for instance) and "
                    "validate the invoice again.",
                    invoice=self.display_name,
                    status=response.status_code,
                    detail=detail,
                )
            )
        values = self._pms_ix_response_values(response, doctype)
        if not values.get("inverted_sequence_number"):
            values = self._pms_ix_get_document(doctype, ix_id) or {}
        self.env["account.invoicexpress.document"]._ix_update_safe(
            entry_id,
            {
                "state": "finalized",
                "invoicexpress_number": values.get("inverted_sequence_number"),
            },
        )
        return values

    def _pms_ix_resume(self, entry, fingerprint):
        """Finalize or link the document registered by an earlier attempt.

        Returns (InvoiceXpress id, document values), or False when the
        registered document cannot be used and a new one has to be created.
        """
        self.ensure_one()
        registry = self.env["account.invoicexpress.document"]
        doctype = entry["doc_type"]
        ix_id = entry["invoicexpress_id"]
        values = self._pms_ix_get_document(doctype, ix_id)
        if values is None:
            registry._ix_update_safe(
                entry["id"],
                {"state": "discarded", "note": _("Not found in InvoiceXpress.")},
            )
            return False
        status = values.get("status")
        if status in IX_VOID_STATES:
            registry._ix_update_safe(
                entry["id"],
                {
                    "state": "discarded",
                    "note": _("Status in InvoiceXpress: %s", status),
                },
            )
            return False
        same_content = entry["fingerprint"] == fingerprint
        same_type = doctype == self.invoicexpress_doc_type
        if status == IX_DRAFT:
            if not (same_content and same_type):
                self._pms_ix_discard(
                    entry["id"],
                    doctype,
                    ix_id,
                    _("The invoice changed after the draft was created."),
                )
                return False
            total_error = self._pms_ix_total_error(values)
            if total_error:
                self._pms_ix_discard(entry["id"], doctype, ix_id, total_error)
                raise UserError(total_error)
            return ix_id, self._pms_ix_finalize(entry["id"], doctype, ix_id)
        # Certified: it can only be linked, never issued again.
        compatible_type = same_type or (
            doctype in IX_INVOICE_TYPES
            and self.invoicexpress_doc_type in IX_INVOICE_TYPES
        )
        if not (same_content and compatible_type):
            raise UserError(
                _(
                    "InvoiceXpress already certified document %(number)s for "
                    "%(invoice)s in an earlier attempt, with a different content or "
                    "type. It cannot be issued again: put the invoice back as it "
                    "was (date, customer and lines) or contact support.",
                    number=values.get("inverted_sequence_number") or ix_id,
                    invoice=self.display_name,
                )
            )
        total_error = self._pms_ix_total_error(values, certified=True)
        if total_error:
            raise UserError(total_error)
        registry_values = {
            "state": "finalized",
            "invoicexpress_number": values.get("inverted_sequence_number"),
        }
        if not same_type:
            # The payment changed since the earlier attempt: the certified
            # type stays, and accounting is told why.
            type_note = self._pms_ix_type_note(doctype)
            self.invoicexpress_doc_type = doctype
            self._pms_ix_message_post(type_note)
            registry_values["note"] = "\n".join(
                note for note in (entry.get("note"), type_note) if note
            )
        registry._ix_update_safe(entry["id"], registry_values)
        return ix_id, values

    def _pms_ix_type_note(self, certified_type):
        """Why the certified document has not the type of the invoice now."""
        self.ensure_one()
        if certified_type == "invoice_receipt":
            return _(
                "InvoiceXpress certified this invoice as an invoice-receipt in "
                "an earlier attempt, when it was paid, and it is not paid now. "
                "An invoice-receipt states that the invoice was paid: apply the "
                "payment to it again, or correct it with a credit note."
            )
        return _(
            "InvoiceXpress certified this invoice as an invoice in an earlier "
            "attempt, before it was paid: it stays an invoice, not an "
            "invoice-receipt."
        )

    def _pms_ix_link(self, ix_id, values):
        self.ensure_one()
        self.invoicexpress_id = ix_id
        self.invoicexpress_account = self._pms_ix_current_account()
        if values.get("permalink"):
            self.invoicexpress_permalink = values["permalink"]
        self._update_values_from_invoicexpress_finalized_response(values)
        self._update_invoicexpress_status()

    def _pms_ix_get_document(self, doctype, ix_id):
        """Values of a document in InvoiceXpress, or None if it does not exist."""
        self.ensure_one()
        api = self.env["account.invoicexpress"]
        response = api.call(
            self.company_id,
            f"{doctype}s/{ix_id}.json",
            "GET",
            raise_errors=False,
        )
        if response.status_code == 404:
            return None
        api._check_http_status(response)
        return self._pms_ix_response_values(response, doctype)

    def _pms_ix_delete_draft(self, doctype, ix_id):
        """Best effort: a draft is not a legal document, it can be deleted."""
        self.ensure_one()
        try:
            self.env["account.invoicexpress"].call(
                self.company_id,
                f"{doctype}s/{ix_id}/change-state.json",
                "PUT",
                payload={"invoice": {"state": "deleted"}},
            )
        except UserError as error:
            _logger.warning(
                "Could not delete InvoiceXpress draft %s %s: %s", doctype, ix_id, error
            )
            return False
        return True

    def _pms_ix_discard(self, entry_id, doctype, ix_id, reason):
        deleted = self._pms_ix_delete_draft(doctype, ix_id)
        note = reason
        if not deleted:
            note = "\n".join([reason, _("The draft could not be deleted.")])
        self.env["account.invoicexpress.document"]._ix_update_safe(
            entry_id, {"state": "discarded", "note": note}
        )

    def _pms_ix_response_values(self, response, doctype):
        """The document inside an InvoiceXpress answer, or an empty dict."""
        try:
            data = response.json()
        except ValueError:
            return {}
        if not isinstance(data, dict):
            return {}
        values = data.get(doctype)
        if not isinstance(values, dict):
            # The documented examples use "invoice" as root for every type.
            values = data.get("invoice")
        if not isinstance(values, dict) and len(data) == 1:
            values = next(iter(data.values()))
        return values if isinstance(values, dict) else {}

    def _pms_ix_send_email(self):
        """Email from InvoiceXpress when configured: never blocks the invoice.

        The document is already certified: failing here would roll the
        invoice back while the legal document stays in InvoiceXpress.
        """
        self.ensure_one()
        try:
            with self.env.cr.savepoint():
                self.with_context(**{DEFER_CTX: False}).action_send_invoicexpress_email(
                    ignore_no_config=True
                )
        except Exception as error:
            # Whatever the reason (mail template included), the certified
            # document must stay linked to the invoice.
            detail = self.env["account.invoicexpress"]._hide_api_key(str(error))
            _logger.warning("InvoiceXpress email of %s failed: %s", self.name, detail)
            self._pms_ix_message_post(
                _(
                    "The document is certified, but InvoiceXpress could not email "
                    "it: %s",
                    detail,
                )
            )

    def _pms_ix_message_post(self, body):
        """Chatter message that never undoes a certification.

        A user without an email address cannot post messages: the message is
        then posted by the system user.
        """
        self.ensure_one()
        try:
            with self.env.cr.savepoint():
                self.message_post(body=body)
        except UserError:
            self.with_user(SUPERUSER_ID).message_post(body=body)

    # -------------------------------------------------------------------------
    # PDF of InvoiceXpress
    # -------------------------------------------------------------------------

    def _pms_ix_pdf_attachment(self):
        """Attachment with the PDF of the certified document."""
        self.ensure_one()
        return self._pms_ix_pdf_attachments()[self.id]

    def _pms_ix_pdf_attachments(self):
        """Attachments with the PDF of these certified invoices, by invoice id.

        The legal document is the one InvoiceXpress certified (its number,
        ATCUD and QR code): it is downloaded the first time it is needed and
        kept on the invoice, under the name Odoo gives to the invoice PDF.
        InvoiceXpress allows 100 requests per minute: a print downloads a few
        PDFs at most (PDF_DOWNLOADS_PARAM). When it stops before having them
        all (that limit, or an error), the PDFs downloaded until then are kept
        all the same, and the message says to print again.
        """
        Attachment = self.env["ir.attachment"].sudo()
        attachments = {}
        for attachment in Attachment.search(
            [
                ("res_model", "=", self._name),
                ("res_id", "in", self.ids),
                ("description", "=", IX_PDF_DESCRIPTION),
            ],
            order="id desc",
        ):
            attachments.setdefault(attachment.res_id, attachment)
        missing = self.filtered(lambda move: move.id not in attachments)
        if not missing:
            return attachments
        missing._pms_ix_check_pdf_config()
        limit = self._pms_ix_pdf_downloads_limit()
        downloaded = {}
        try:
            missing[:limit]._pms_ix_download_pdfs(downloaded)
        except UserError as error:
            missing._pms_ix_keep_pdfs(downloaded)
            if not downloaded:
                raise
            raise UserError(
                "\n".join(
                    [error.args[0], missing._pms_ix_pdf_progress(len(downloaded))]
                )
            ) from None
        if len(missing) > limit:
            missing._pms_ix_keep_pdfs(downloaded)
            raise UserError(
                "\n".join(
                    [
                        _(
                            "The PDFs of InvoiceXpress are downloaded a few at a "
                            "time: it allows a limited number of requests per "
                            "minute."
                        ),
                        missing._pms_ix_pdf_progress(len(downloaded)),
                    ]
                )
            )
        for move in missing:
            attachments[move.id] = Attachment.create(
                move._pms_ix_pdf_attachment_vals(downloaded[move.id])
            )
        return attachments

    def _pms_ix_pdf_attachment_vals(self, content):
        self.ensure_one()
        return {
            "name": self._get_report_attachment_filename(),
            "res_model": self._name,
            "res_id": self.id,
            "raw": content,
            "mimetype": "application/pdf",
            "description": IX_PDF_DESCRIPTION,
        }

    def _pms_ix_pdf_progress(self, done):
        return _(
            "%(done)s of the %(total)s PDFs missing were downloaded and kept: print "
            "again in a minute for the next ones.",
            done=done,
            total=len(self),
        )

    def _pms_ix_pdf_downloads_limit(self):
        value = self.env["ir.config_parameter"].sudo().get_param(PDF_DOWNLOADS_PARAM)
        try:
            return max(int(value), 1) if value else DEFAULT_PDF_DOWNLOADS
        except ValueError:
            return DEFAULT_PDF_DOWNLOADS

    def _pms_ix_check_pdf_config(self):
        for move in self:
            if not move.company_id.sudo().has_invoicexpress:
                raise UserError(
                    _(
                        "%s is certified by InvoiceXpress and its PDF can only come "
                        "from InvoiceXpress, which is not configured in the company.",
                        move.display_name,
                    )
                )
        self._pms_ix_check_account()

    def _pms_ix_keep_pdfs(self, downloaded):
        """Keep the PDFs downloaded by a print that stops: the transaction
        that downloaded them is rolled back, and the next print would ask
        InvoiceXpress for them again."""
        if not downloaded:
            return
        vals_list = [
            move._pms_ix_pdf_attachment_vals(downloaded[move.id])
            for move in self
            if move.id in downloaded
        ]
        try:
            with self.env.registry.cursor() as cr:
                env = api.Environment(cr, SUPERUSER_ID, {})
                env["ir.attachment"].create(vals_list)
        except Exception:
            _logger.exception("Could not keep the PDFs of InvoiceXpress")

    def _pms_ix_download_pdfs(self, downloaded):
        """Download the PDFs of these invoices into ``downloaded`` (by id).

        InvoiceXpress answers 202 while it generates a PDF: every invoice is
        asked once per round, with a single pause between two rounds.
        """
        api = self.env["account.invoicexpress"]
        pending = self
        for attempt in range(IX_PDF_POLLS):
            if attempt:
                self._pms_ix_pdf_wait(attempt)
            generating = self.browse()
            for move in pending:
                url = move._pms_ix_pdf_url()
                if not url:
                    generating |= move
                    continue
                downloaded[move.id] = api._pms_ix_download(url)
            pending = generating
            if not pending:
                return downloaded
        raise UserError(
            _(
                "InvoiceXpress is still preparing the PDF of %s. Try again in a "
                "few seconds.",
                pending[0].display_name,
            )
        )

    def _pms_ix_pdf_url(self):
        """Where InvoiceXpress publishes the PDF, or None while generating it."""
        self.ensure_one()
        api = self.env["account.invoicexpress"]
        response = api.call(
            self.company_id,
            f"api/pdf/{self.invoicexpress_id}.json",
            "GET",
            raise_errors=False,
        )
        if response.status_code == 202:
            return None
        if response.status_code == 404:
            raise UserError(_("InvoiceXpress has no PDF for %s.", self.display_name))
        api._check_http_status(response)
        try:
            url = response.json()["output"]["pdfUrl"]
        except (ValueError, KeyError, TypeError):
            url = None
        if not url:
            raise UserError(
                _("Something went wrong: the InvoiceXpress response looks empty.")
            )
        return url

    def _pms_ix_pdf_wait(self, attempt):
        """Pause between two requests for a PDF that is being generated."""
        time.sleep(min(attempt, 3))

    # -------------------------------------------------------------------------
    # Overrides of l10n_pt_account_invoicexpress
    # -------------------------------------------------------------------------

    def action_create_invoicexpress_invoice(self):
        """Certify invoices validated without InvoiceXpress (before the key
        was set, for instance).

        The button is hidden in l10n_pt_account_invoicexpress, but the method
        is public: a draft is never certified (it could be changed or deleted
        afterwards), and only an administrator certifies a validated invoice,
        through the same flow as the validation.
        """
        if self.env.context.get(DEFER_CTX):
            # Called from _post: the document is created after the folio
            # payments are reconciled, see _post above.
            return
        to_certify = self.filtered(lambda move: move._pms_ix_must_certify())
        if not to_certify:
            return
        not_posted = to_certify.filtered(lambda move: move.state != "posted")
        if not_posted:
            raise UserError(
                _(
                    "InvoiceXpress certifies only validated invoices: validate "
                    "%s and it is certified at once.",
                    ", ".join(not_posted.mapped("display_name")),
                )
            )
        if not self.env.is_system():
            raise UserError(
                _(
                    "Only administrators can certify invoices validated without "
                    "InvoiceXpress: their date may be earlier than the last "
                    "document of the series."
                )
            )
        to_certify._pms_ix_check_lines()
        to_certify._pms_ix_check_amounts()
        for invoice in to_certify:
            invoice._pms_ix_certify()

    def action_send_invoicexpress_email(self, ignore_no_config=False):
        if self.env.context.get(DEFER_CTX):
            return
        self.filtered("can_invoicexpress_email")._pms_ix_check_account()
        return super().action_send_invoicexpress_email(
            ignore_no_config=ignore_no_config
        )

    def _update_invoicexpress_status(self):
        # Same fallback as _pms_ix_message_post for the message of the
        # original, posted once the document is certified.
        try:
            with self.env.cr.savepoint():
                return super()._update_invoicexpress_status()
        except UserError:
            return super(
                AccountMove, self.with_user(SUPERUSER_ID)
            )._update_invoicexpress_status()

    def _mark_invoice_paid(self):
        """Never move InvoiceXpress documents to settled.

        An invoice-receipt is settled when it is finalized and InvoiceXpress
        settles credit notes itself: asking again fails ("settled to settled is
        not allowed") at commit time, after the document was certified. Marking
        invoices as paid is only needed with cash accounting (IVA de caixa).
        """
        return

    def button_draft(self):
        certified = self.filtered("invoicexpress_id")
        if certified:
            raise UserError(
                _(
                    "%(invoices)s cannot be reset to draft: it is a legal document "
                    "certified by InvoiceXpress. Issue a credit note to correct or "
                    "cancel it.",
                    invoices=", ".join(certified.mapped("display_name")),
                )
            )
        return super().button_draft()

    def _must_check_constrains_date_sequence(self):
        # The number of a certified invoice comes from InvoiceXpress: the year
        # of its series is not Odoo's to check.
        return super()._must_check_constrains_date_sequence() and not (
            self.invoicexpress_id
        )
