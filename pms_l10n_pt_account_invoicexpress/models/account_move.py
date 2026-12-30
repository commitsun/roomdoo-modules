import logging

from odoo import SUPERUSER_ID, _, models
from odoo.exceptions import UserError
from odoo.tools import float_repr, float_round

_logger = logging.getLogger(__name__)

# While set, l10n_pt_account_invoicexpress does not create the document inside
# _post: the bridge creates it afterwards, once the folio payments have been
# reconciled (see AccountMove._post).
DEFER_CTX = "pms_ix_defer_document"
# Decimals of the unit price sent to InvoiceXpress (its answers carry 4).
UNIT_PRICE_DIGITS_PARAM = "pms_l10n_pt_account_invoicexpress.unit_price_digits"
DEFAULT_UNIT_PRICE_DIGITS = 4


class AccountMove(models.Model):
    _inherit = "account.move"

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
        # Same order as the names given by _post, so that a number coming back
        # from InvoiceXpress never collides with the temporary name of an
        # invoice of the same batch that has not been renamed yet.
        to_certify = posted.filtered(lambda move: move._pms_ix_must_certify())
        for move in to_certify.sorted(
            lambda move: (move.date, move.ref or "", move.id)
        ):
            move._pms_ix_certify()
        return posted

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

    def _pms_ix_total_error(self, values):
        """Message when the total of an InvoiceXpress document is not ours.

        An answer without a total leaves the check made before calling
        InvoiceXpress (_pms_ix_check_amounts) as the only one.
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
        if currency.compare_amounts(ix_total, total):
            return _(
                "InvoiceXpress computed a total of %(ix_total)s for %(invoice)s, "
                "whose total is %(total)s. The document was not finalized. Contact "
                "support.",
                ix_total=float_repr(ix_total, 2),
                invoice=self.display_name,
                total=float_repr(total, 2),
            )
        return False

    # -------------------------------------------------------------------------
    # Payload
    # -------------------------------------------------------------------------

    def _prepare_invoicexpress_lines(self):
        items = super()._prepare_invoicexpress_lines()
        for item in items:
            item["unit_price"] = self._pms_ix_round_unit_price(item["unit_price"])
        return items

    # -------------------------------------------------------------------------
    # Document in InvoiceXpress
    # -------------------------------------------------------------------------

    def _pms_ix_create_document(self):
        """Create the document, check its total and finalize it."""
        self.ensure_one()
        if not self.invoicexpress_doc_type:
            raise UserError(
                _(
                    "%s has no InvoiceXpress document type.",
                    self.display_name,
                )
            )
        # The customer and the taxes are created in InvoiceXpress on the way and
        # their ids written back: a receptionist may not write taxes.
        payload = self.sudo()._prepare_invoicexpress_vals()
        api = self.env["account.invoicexpress"]
        doctype = self.invoicexpress_doc_type
        response = api.call(
            self.company_id, f"{doctype}s.json", "POST", payload=payload
        )
        values = self._pms_ix_response_values(response, doctype)
        if not values.get("id"):
            raise UserError(
                _("Something went wrong: the InvoiceXpress response looks empty.")
            )
        ix_id = str(values["id"])
        if values.get("total") in (None, ""):
            values = self._pms_ix_get_document(doctype, ix_id) or values
        total_error = self._pms_ix_total_error(values)
        if total_error:
            self._pms_ix_delete_draft(doctype, ix_id)
            raise UserError(total_error)
        self._pms_ix_link(ix_id, self._pms_ix_finalize(doctype, ix_id))

    def _pms_ix_finalize(self, doctype, ix_id):
        """Finalize a draft document: from here on it is a legal document."""
        self.ensure_one()
        api = self.env["account.invoicexpress"]
        response = api.call(
            self.company_id,
            f"{doctype}s/{ix_id}/change-state.json",
            "PUT",
            payload={"invoice": {"state": "finalized"}},
        )
        values = self._pms_ix_response_values(response, doctype)
        if not values.get("inverted_sequence_number"):
            values = self._pms_ix_get_document(doctype, ix_id) or {}
        return values

    def _pms_ix_link(self, ix_id, values):
        self.ensure_one()
        self.invoicexpress_id = ix_id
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
    # Overrides of l10n_pt_account_invoicexpress
    # -------------------------------------------------------------------------

    def action_create_invoicexpress_invoice(self):
        if self.env.context.get(DEFER_CTX):
            # Called from _post: the document is created after the folio
            # payments are reconciled, see _post above.
            return
        for invoice in self.filtered(lambda move: move._pms_ix_must_certify()):
            invoice._pms_ix_check_lines()
            invoice._pms_ix_check_amounts()
            invoice._pms_ix_create_document()

    def action_send_invoicexpress_email(self, ignore_no_config=False):
        if self.env.context.get(DEFER_CTX):
            return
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
