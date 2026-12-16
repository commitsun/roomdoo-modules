import re
import smtplib
from typing import Annotated

from fastapi import Depends, Query
from fastapi.responses import JSONResponse, Response

from odoo import SUPERUSER_ID, Command, _, api, fields, models, tools
from odoo.exceptions import MissingError, UserError
from odoo.osv import expression
from odoo.tools.misc import format_date, get_lang

from odoo.addons.account.models.account_move import AccountMove
from odoo.addons.base.models.ir_mail_server import MailDeliveryException
from odoo.addons.extendable_fastapi.schemas import PagedCollection
from odoo.addons.fastapi.dependencies import (
    paging,
)
from odoo.addons.fastapi.schemas import Paging
from odoo.addons.pms_fastapi.dependencies import (
    AuthenticatedEnv,
    create_order_dependency,
)
from odoo.addons.pms_fastapi.models.fastapi_endpoint import pms_api_router
from odoo.addons.pms_fastapi.models.folio_sale_line import (
    FOLIO_INVOICE_LINE_DESCRIPTIONS_CTX,
)
from odoo.addons.pms_fastapi.schemas.email_template import EmailCreate, EmailTemplate
from odoo.addons.pms_fastapi.schemas.invoice import (
    INVOICE_ORDER_MAPPING,
    InvoiceDetail,
    InvoiceInput,
    InvoiceOrderField,
    InvoiceSearch,
    InvoiceSummary,
    ReconcilablePayment,
    ReconciliationCreate,
    ReportFormatEnum,
    ShareUrl,
)
from odoo.addons.pms_fastapi.utils import (
    ApiProblem,
    FilteredModelAdapter,
    build_problem,
)


class _ApiProblem(ApiProblem):
    """Invoice-router problem, caught by this router's local handlers."""


INVOICE_REPORT_MAX_RECORDS = 5000
INVOICE_PDF_REPORT_MAX_RECORDS = 100

_PAYMENT_ID_RE = re.compile(r"^payment_(\d+)$")

InvoiceOrderDependency = create_order_dependency(
    InvoiceOrderField, INVOICE_ORDER_MAPPING, ["-invoice_date,-name"]
)


@pms_api_router.get(
    "/invoices",
    response_model=PagedCollection[InvoiceSummary],
    tags=["invoice"],
)
async def list_invoices(
    env: AuthenticatedEnv,
    filters: Annotated[InvoiceSearch, Depends()],
    paging: Annotated[Paging, Depends(paging)],
    orderBy: Annotated[str, Depends(InvoiceOrderDependency)],
) -> PagedCollection[InvoiceSummary]:
    """List invoices with pagination and filtering"""
    count, invoices = (
        env["pms_api_invoice.invoice_router.helper"]
        .new()
        ._search(paging, filters, orderBy)
    )
    return PagedCollection[InvoiceSummary](
        count=count,
        items=[InvoiceSummary.from_account_move(invoice) for invoice in invoices],
    )


@pms_api_router.get(
    "/invoices/extra-features", response_model=list[str], tags=["invoice"]
)
async def invoice_extra_features(
    env: AuthenticatedEnv,
) -> list[str]:
    return env["pms_api_invoice.invoice_router.helper"].extra_features()


@pms_api_router.get(
    "/invoices/validate-contact",
    tags=["invoice"],
    status_code=204,
    responses={
        204: {"description": "Contact meets invoicing requirements."},
        422: {"description": "Contact does not meet invoicing requirements."},
    },
    response_class=Response,
)
async def validate_invoice_contact(
    env: AuthenticatedEnv,
    pmsPropertyId: Annotated[
        int,
        Query(description="ID of the property whose invoicing rules are validated."),
    ],
    contactId: Annotated[
        int,
        Query(description="ID of the contact to validate as invoicing customer."),
    ],
) -> Response:
    """Validate if a contact meets the invoicing requirements of a property."""
    return (
        env["pms_api_invoice.invoice_router.helper"]
        .new()
        ._validate_contact(pmsPropertyId, contactId)
    )


@pms_api_router.get(
    "/invoices/{invoice_id}",
    response_model=InvoiceDetail,
    tags=["invoice"],
    responses={404: {"description": "Invoice not found"}},
)
async def get_invoice(
    env: AuthenticatedEnv,
    invoice_id: int,
):
    """Get detail info of an invoice for editing purposes."""
    return env["pms_api_invoice.invoice_router.helper"].new()._get_invoice(invoice_id)


@pms_api_router.put(
    "/invoices/{invoice_id}",
    response_model=InvoiceDetail,
    tags=["invoice"],
)
async def edit_invoice(
    env: AuthenticatedEnv,
    invoice_id: int,
    payload: InvoiceInput,
    confirmRefund: Annotated[
        bool,
        Query(
            description=(
                "Required when the invoice is validated. Without this flag, "
                "editing a validated invoice returns 409."
            ),
        ),
    ] = False,
):
    """Edit an existing invoice as a full replacement.

    Supports lines from multiple folios of the same property.

    Drafts are rewritten in-place (same id). Validated invoices, when
    confirmRefund=true, generate a full refund that cancels the original
    and a new corrected invoice in draft (different id) whose `replaces`
    points to the original.

    The corrected invoice does not inherit the dates of the original: sent
    back unchanged, or null, they leave it undated, and it takes the current
    date when it is validated. A different invoiceDate is kept, and refused
    with 422 if it is earlier than the refund.

    A validated invoice whose only change is `narration` is not refunded:
    the notes are written on the invoice itself (same id) and confirmRefund
    is not needed.
    """
    return (
        env["pms_api_invoice.invoice_router.helper"]
        .new()
        ._edit_invoice(invoice_id, payload, confirmRefund)
    )


@pms_api_router.delete(
    "/invoices/{invoice_id}",
    response_model=InvoiceDetail,
    tags=["invoice"],
    responses={
        200: {
            "description": (
                "Validated invoice cancelled; returns the credit note that "
                "reverses it."
            )
        },
        204: {"description": "Draft invoice deleted."},
        404: {"description": "Invoice not found"},
        409: {
            "description": (
                "Invoice cannot be deleted in its current state, or refund "
                "confirmation required."
            )
        },
    },
)
async def delete_invoice(
    env: AuthenticatedEnv,
    invoice_id: int,
    confirmRefund: Annotated[
        bool,
        Query(
            description=(
                "Required when the invoice is validated. Without this flag, "
                "deleting a validated invoice returns 409."
            ),
        ),
    ] = False,
    reason: Annotated[
        str | None,
        Query(
            description=(
                "Reason for the cancellation, recorded on the credit note. "
                "Only used when the invoice is validated."
            ),
        ),
    ] = None,
):
    """Delete a draft invoice or cancel a validated one.

    Drafts are deleted in place and the endpoint returns 204. Validated
    invoices, when confirmRefund=true, generate a full refund that cancels
    the original; the endpoint returns the resulting credit note.
    """
    return (
        env["pms_api_invoice.invoice_router.helper"]
        .new()
        ._delete_invoice(invoice_id, confirmRefund, reason)
    )


@pms_api_router.post(
    "/invoices/{id}/validate",
    response_model=InvoiceSummary,
    tags=["invoice"],
)
async def validate_invoice(
    env: AuthenticatedEnv,
    id: int,
) -> InvoiceSummary:
    """Validate a draft invoice."""
    return env["pms_api_invoice.invoice_router.helper"].new()._validate_invoice(id)


@pms_api_router.post(
    "/invoices/{invoice_id}/reconciliations",
    response_model=InvoiceDetail,
    tags=["invoice"],
)
async def create_reconciliation(
    env: AuthenticatedEnv,
    invoice_id: int,
    payload: ReconciliationCreate,
):
    """Reconcile an existing payment with the invoice.

    The backend decides how much of the payment is applied, up to the
    invoice's residual amount.
    """
    return (
        env["pms_api_invoice.invoice_router.helper"]
        .new()
        ._create_reconciliation(invoice_id, payload)
    )


@pms_api_router.delete(
    "/invoices/{invoice_id}/reconciliations/{reconciliation_id}",
    response_model=InvoiceDetail,
    tags=["invoice"],
)
async def delete_reconciliation(
    env: AuthenticatedEnv,
    invoice_id: int,
    reconciliation_id: str,
):
    """Undo a previously applied reconciliation between a payment and the invoice."""
    return (
        env["pms_api_invoice.invoice_router.helper"]
        .new()
        ._delete_reconciliation(invoice_id, reconciliation_id)
    )


@pms_api_router.get(
    "/invoices/{invoice_id}/reconcilable-payments",
    response_model=list[ReconcilablePayment],
    tags=["invoice"],
)
async def list_reconcilable_payments(
    env: AuthenticatedEnv,
    invoice_id: int,
):
    """List payments that can be reconciled with the given invoice.

    Returns payments belonging to the folio associated with the invoice,
    or payments of the invoice's customer when the invoice has no folio.
    Only payments with available (non-fully-reconciled) amount are returned.
    """
    return (
        env["pms_api_invoice.invoice_router.helper"]
        .new()
        ._get_reconcilable_payments(invoice_id)
    )


@pms_api_router.get(
    "/invoices/{invoice_id}/email-template",
    response_model=EmailTemplate,
    tags=["invoice"],
    responses={
        404: {"description": "Invoice not found"},
        422: {"description": "Invalid language code"},
    },
)
async def get_invoice_email_template(
    env: AuthenticatedEnv,
    invoice_id: int,
    lang: Annotated[
        str | None,
        Query(
            description=(
                "Language code to render the template in (see GET /languages). "
                "Defaults to the invoice contact's language, then the "
                "establishment's language."
            ),
        ),
    ] = None,
):
    """Render the invoice email template (subject and HTML body).

    Pure render meant to pre-fill the send modal: it persists nothing and has
    no side effects, and returns no recipients. The body is resolved with the
    invoice data (reference, establishment, amount, IBAN).
    """
    return (
        env["pms_api_invoice.invoice_router.helper"]
        .new()
        ._get_email_template(invoice_id, lang)
    )


@pms_api_router.post(
    "/invoices/{invoice_id}/emails",
    tags=["invoice"],
    status_code=204,
    responses={
        204: {"description": "Invoice email accepted by the outgoing mail server."},
        404: {"description": "Invoice not found"},
        422: {
            "description": (
                "No recipients, invalid email, unknown contact or contact "
                "without email"
            )
        },
        502: {"description": "Outgoing mail server rejected the message"},
    },
    response_class=Response,
)
async def send_invoice_email(
    env: AuthenticatedEnv,
    invoice_id: int,
    payload: EmailCreate,
) -> Response:
    """Send the invoice by email, synchronously, with the PDF attached.

    Subject and body come final from the modal (see GET
    /invoices/{invoice_id}/email-template). Recipients are the union of
    contactIds and emailAddresses; at least one is required. Success means the
    outgoing mail server accepted the message, not that it was delivered.
    """
    return (
        env["pms_api_invoice.invoice_router.helper"]
        .new()
        ._send_email(invoice_id, payload)
    )


@pms_api_router.get(
    "/invoices/{id}/share",
    response_model=ShareUrl,
    tags=["invoice"],
)
async def get_invoice_share_url(
    env: AuthenticatedEnv,
    id: int,
) -> ShareUrl:
    """Get a public share URL with token for the given invoice."""
    return env["pms_api_invoice.invoice_router.helper"].new()._get_invoice_share_url(id)


@pms_api_router.get(
    "/invoices/{id}/report",
    tags=["invoice"],
    responses={
        200: {"content": {"application/pdf": {}}},
    },
    response_class=Response,
)
async def get_invoice_report(
    env: AuthenticatedEnv,
    id: int,
) -> Response:
    """Download the PDF report for a specific invoice."""
    return env["pms_api_invoice.invoice_router.helper"].new()._get_invoice_pdf(id)


@pms_api_router.post(
    "/invoices/report",
    tags=["invoice"],
    responses={
        200: {"content": {"application/pdf": {}}},
    },
    response_class=Response,
)
async def get_invoices_report(
    env: AuthenticatedEnv,
    filters: Annotated[InvoiceSearch, Depends()],
    ids: Annotated[
        list[int] | None,
        Query(
            description="Invoice IDs to include in the report. "
            "Mutually exclusive with filter parameters.",
        ),
    ] = None,
) -> Response:
    """Download a single PDF with one or more invoices.

    Pass either an explicit list of `ids` or filter parameters.
    Returns the same PDF format as downloading an individual invoice,
    concatenating all selected invoices.
    """
    return (
        env["pms_api_invoice.invoice_router.helper"]
        .new()
        ._get_invoices_pdf(filters, ids)
    )


@pms_api_router.post(
    "/invoices/accounting-report",
    tags=["invoice"],
    responses={
        200: {
            "content": {
                "application/pdf": {},
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": {},
            }
        },
    },
    response_class=Response,
)
async def invoices_report(
    env: AuthenticatedEnv,
    report_format: Annotated[
        ReportFormatEnum,
        Query(alias="format", description="Output file format."),
    ],
    filters: Annotated[InvoiceSearch, Depends()],
    ids: Annotated[
        list[int] | None,
        Query(
            description="Invoice IDs to include in the report. "
            "Mutually exclusive with filter parameters.",
        ),
    ] = None,
) -> Response:
    """Generate and download an invoice report in PDF or Excel format."""
    return (
        env["pms_api_invoice.invoice_router.helper"]
        .new()
        ._generate_report(report_format, filters, ids)
    )


class PmsApiInvoiceRouterHelper(models.AbstractModel):
    _name = "pms_api_invoice.invoice_router.helper"
    _description = "PMS API Invoice Router Helper"

    def _get_domain_adapter(self):
        return [("move_type", "in", ["out_invoice", "out_refund"])]

    def _get_multicompany_rule(self):
        return []

    @property
    def model_adapter(self) -> FilteredModelAdapter[AccountMove]:
        base_domain = self._get_domain_adapter()
        multicompany_domain = self._get_multicompany_rule()
        model_domain = expression.AND([base_domain, multicompany_domain])
        return FilteredModelAdapter[AccountMove](self.env, model_domain)

    def get(self, record_id) -> AccountMove:
        return self.model_adapter.get(record_id)

    def _search(self, paging, params, order) -> tuple[int, AccountMove]:
        return self.model_adapter.search_with_count(
            params.to_odoo_domain(self.env),
            limit=paging.limit,
            offset=paging.offset,
            order=order,
            context=params.to_odoo_context(self.env),
        )

    def count(self, params=None) -> int:
        if params:
            domain = params.to_odoo_domain(self.env)
        else:
            domain = []
        return self.model_adapter.count(domain)

    @api.model
    def extra_features(self):
        return []

    # -- Invoice detail (GET /invoices/{id}) --

    def _get_invoice(self, invoice_id):
        try:
            invoice = self.get(invoice_id)
        except MissingError:
            return JSONResponse(
                status_code=404,
                content={
                    "type": "/errors/not-found",
                    "title": _("Not found"),
                    "status": 404,
                    "detail": _("Invoice not found."),
                },
                media_type="application/problem+json",
            )
        return InvoiceDetail.from_account_move(invoice)

    # -- Invoice delete (DELETE /invoices/{id}) --

    def _delete_invoice(self, invoice_id, confirm_refund=False, reason=None):
        try:
            invoice = self.get(invoice_id)
        except MissingError:
            return JSONResponse(
                status_code=404,
                content={
                    "type": "/errors/not-found",
                    "title": _("Not found"),
                    "status": 404,
                    "detail": _("Invoice not found."),
                },
                media_type="application/problem+json",
            )
        try:
            if invoice.state == "cancel":
                self._raise_problem(
                    409,
                    "/errors/invoice-not-deletable",
                    _("Invoice not deletable"),
                    _("Cancelled invoices cannot be deleted."),
                )
            if invoice.state == "draft":
                invoice.unlink()
                return Response(status_code=204)
            if not confirm_refund:
                self._raise_problem(
                    409,
                    "/errors/invoice-refund-confirmation-required",
                    _("Refund confirmation required"),
                    _(
                        "This invoice is validated. Deleting it will generate "
                        "a refund that cancels it. Confirm by passing "
                        "confirmRefund=true."
                    ),
                )
            credit_note = self._cancel_posted_invoice(invoice, reason)
        except _ApiProblem as problem:
            return problem.response
        return InvoiceDetail.from_account_move(credit_note)

    # -- Invoice edit (PUT /invoices/{id}) --

    @staticmethod
    def _raise_problem(status, type_, title, detail, **extra):
        raise _ApiProblem(build_problem(status, type_, title, detail, **extra))

    def _edit_invoice(self, invoice_id, payload, confirm_refund):
        try:
            invoice = self.get(invoice_id)
        except MissingError:
            return JSONResponse(
                status_code=404,
                content={
                    "type": "/errors/not-found",
                    "title": _("Not found"),
                    "status": 404,
                    "detail": _("Invoice not found."),
                },
                media_type="application/problem+json",
            )
        try:
            # Savepoint so a failure after lines have been rewritten (draft) or
            # after the refund has been posted (posted) does not leave the
            # invoice half-edited: Odoo constraints run post-write, so the
            # mutation is already in the cursor when a later _ApiProblem
            # is raised and would otherwise be committed alongside the error.
            with self.env.cr.savepoint():
                if invoice.state == "cancel":
                    self._raise_problem(
                        409,
                        "/errors/invoice-not-editable",
                        _("Invoice not editable"),
                        _("Cancelled invoices cannot be edited."),
                    )
                if invoice.state == "posted" and self._edit_changes_only_narration(
                    invoice, payload
                ):
                    # The notes are not part of what the invoice bills, so
                    # they are corrected on the invoice itself.
                    invoice.write({"narration": payload.narration})
                    return InvoiceDetail.from_account_move(invoice)
                if invoice.reversal_move_id.filtered(lambda m: m.state != "cancel"):
                    self._raise_problem(
                        409,
                        "/errors/invoice-not-editable",
                        _("Invoice not editable"),
                        _("Refunded invoices cannot be edited."),
                    )
                if invoice.state == "posted" and not confirm_refund:
                    self._raise_problem(
                        409,
                        "/errors/invoice-refund-confirmation-required",
                        _("Refund confirmation required"),
                        _(
                            "This invoice is validated. Editing it will generate "
                            "a refund and a new corrected invoice. Confirm by "
                            "passing confirmRefund=true."
                        ),
                    )
                sale_lines = self._edit_resolve_sale_lines(payload)
                tax_problem = self._price_excluded_taxes_problem(sale_lines.tax_ids)
                if tax_problem:
                    raise _ApiProblem(tax_problem)
                downpayment_lines = self._edit_resolve_downpayment_lines(
                    payload, sale_lines
                )
                pms_property = self._edit_resolve_property(sale_lines)
                partner = self._edit_resolve_partner(payload, pms_property)
                self._edit_check_quantities(
                    payload, sale_lines, current_invoice=invoice
                )
                if payload.partner is None:
                    limit_problem = self._simplified_limit_problem(
                        sale_lines,
                        {line.id: line.quantity for line in payload.folioLines},
                        pms_property,
                    )
                    if limit_problem:
                        raise _ApiProblem(limit_problem)
                self._edit_check_composition(
                    sale_lines, downpayment_lines, current_invoice=invoice
                )
                if invoice.state == "draft":
                    result = self._edit_draft_invoice(
                        invoice, payload, sale_lines, downpayment_lines, partner
                    )
                else:
                    result = self._edit_posted_invoice(
                        invoice, payload, sale_lines, downpayment_lines, partner
                    )
        except _ApiProblem as problem:
            return problem.response
        return InvoiceDetail.from_account_move(result)

    def _edit_changes_only_narration(self, invoice, payload):
        """Tell whether the request leaves the invoice as it is, notes aside.

        The request is a full replacement, so it is compared with what the
        invoice holds now, as the client read it: customer, folio lines with
        their quantity and description, down payments and dates. Anything
        that cannot be matched counts as a change, and the invoice is then
        refunded and replaced as usual.
        """
        various = self.env.ref("pms.various_pms_partner", raise_if_not_found=False)
        if payload.partner is None:
            if not various or invoice.partner_id.commercial_partner_id != various:
                return False
        elif payload.partner != invoice.partner_id.id:
            return False
        if payload.invoiceDate and payload.invoiceDate != invoice.invoice_date:
            return False
        due_date = payload.invoiceDateDue
        if due_date and due_date != invoice.invoice_date_due:
            return False
        current = InvoiceDetail.from_account_move(invoice)
        if sorted(payload.downpaymentLines) != sorted(current.downpaymentLines):
            return False
        current_lines = {line.id: line for line in current.folioLines}
        if sorted(line.id for line in payload.folioLines) != sorted(current_lines):
            return False
        precision = self.env["decimal.precision"].precision_get(
            "Product Unit of Measure"
        )
        for line in payload.folioLines:
            current_line = current_lines.get(line.id)
            if (
                not current_line
                or line.description != current_line.description
                or tools.float_compare(
                    line.quantity, current_line.quantity, precision_digits=precision
                )
            ):
                return False
        return True

    def _edit_resolve_sale_lines(self, payload):
        line_ids = [fl.id for fl in payload.folioLines]
        if len(line_ids) != len(set(line_ids)):
            self._raise_problem(
                422,
                "/errors/duplicate-sale-lines",
                _("Duplicate sale lines"),
                _("Each folio line can only appear once in the request."),
            )
        sale_lines = self.env["folio.sale.line"].sudo().browse(line_ids).exists()
        missing = set(line_ids) - set(sale_lines.ids)
        if missing:
            self._raise_problem(
                404,
                "/errors/sale-lines-not-found",
                _("Sale lines not found"),
                _("Some folio lines could not be found."),
                missingFolioLineIds=sorted(missing),
            )
        invalid_kind = sale_lines.filtered(lambda r: r.display_type or r.is_downpayment)
        if invalid_kind:
            self._raise_problem(
                422,
                "/errors/invalid-folio-line",
                _("Invalid folio line"),
                _("Sections, notes and down payments cannot be sent as folioLines."),
                invalidFolioLineIds=invalid_kind.ids,
            )
        return sale_lines

    def _edit_resolve_downpayment_lines(self, payload, sale_lines):
        if not payload.downpaymentLines:
            return self.env["folio.sale.line"]
        ids = list(set(payload.downpaymentLines))
        if len(ids) != len(payload.downpaymentLines):
            self._raise_problem(
                422,
                "/errors/duplicate-downpayment-lines",
                _("Duplicate down-payment invoices"),
                _("Each down-payment invoice can only appear once in the request."),
            )
        dp_invoices = self.env["account.move"].sudo().browse(ids).exists()
        missing = set(ids) - set(dp_invoices.ids)
        if missing:
            self._raise_problem(
                404,
                "/errors/downpayment-lines-not-found",
                _("Down-payment invoices not found"),
                _("Some down-payment invoices could not be found."),
                missingDownpaymentLineIds=sorted(missing),
            )
        not_downpayment = dp_invoices.filtered(lambda m: not m._is_downpayment())
        if not_downpayment:
            self._raise_problem(
                422,
                "/errors/invalid-downpayment-line",
                _("Invalid down-payment invoice"),
                _("Only down-payment invoices are accepted as downpaymentLines."),
                invalidDownpaymentLineIds=not_downpayment.ids,
            )
        folio_ids = set(sale_lines.folio_id.ids)
        out_of_scope = dp_invoices.filtered(
            lambda m: not set(m.folio_ids.ids) & folio_ids
        )
        if out_of_scope:
            self._raise_problem(
                422,
                "/errors/downpayment-line-out-of-scope",
                _("Down-payment invoice out of scope"),
                _(
                    "Down-payment invoices must belong to the same folios as"
                    " folioLines."
                ),
                outOfScopeDownpaymentLineIds=out_of_scope.ids,
            )
        return dp_invoices.invoice_line_ids.folio_line_ids.filtered("is_downpayment")

    def _edit_resolve_property(self, sale_lines):
        properties = sale_lines.mapped("pms_property_id")
        if len(properties) > 1:
            self._raise_problem(
                422,
                "/errors/multiple-properties",
                _("Folio lines from multiple properties"),
                _("All folio lines must belong to the same property."),
                propertyIds=properties.ids,
            )
        return properties

    def _edit_resolve_partner(self, payload, pms_property):
        if payload.partner is None:
            return self.env.ref("pms.various_pms_partner")
        partner = self.env["res.partner"].sudo().browse(payload.partner).exists()
        if not partner:
            self._raise_problem(
                404,
                "/errors/not-found",
                _("Contact not found"),
                _("Customer not found."),
            )
        various = self.env.ref("pms.various_pms_partner", raise_if_not_found=False)
        if various and partner.id == various.id:
            return partner
        errors = self._get_contact_validation_errors(partner, pms_property)
        if errors:
            self._raise_problem(
                422,
                "/errors/invoicing-validation-failed",
                _("Invoicing validation failed"),
                _("Customer does not meet invoicing requirements."),
                errors=errors,
            )
        return partner

    def _edit_check_quantities(self, payload, sale_lines, current_invoice):
        sale_lines_by_id = {sl.id: sl for sl in sale_lines}
        qty_errors = []
        # When editing a draft, requested qty can include the qty already
        # invoiced by this very draft (it'll be released on rewrite).
        current_invoice_lines = (
            current_invoice.invoice_line_ids if current_invoice else None
        )
        for payload_line in payload.folioLines:
            sale_line = sale_lines_by_id[payload_line.id]
            available = sale_line.qty_to_invoice
            if current_invoice_lines:
                available += sum(
                    line.quantity
                    for line in current_invoice_lines
                    if sale_line in line.folio_line_ids
                )
            if payload_line.quantity > available:
                qty_errors.append(
                    {
                        "folioLineId": sale_line.id,
                        "requested": payload_line.quantity,
                        "pending": available,
                    }
                )
        if qty_errors:
            self._raise_problem(
                422,
                "/errors/quantity-exceeds-pending",
                _("Quantity to invoice exceeds pending quantity"),
                _(
                    "One or more folio lines were asked to invoice more "
                    "than their pending quantity."
                ),
                lines=qty_errors,
            )

    @staticmethod
    def _edit_quantity_invoiced_elsewhere(line, current_invoice):
        """Net quantity of a folio line in the invoices other than the edited one.

        Refunds subtract, so an invoice that was corrected does not count.
        """
        return sum(
            -invoice_line.quantity
            if invoice_line.move_id.move_type == "out_refund"
            else invoice_line.quantity
            for invoice_line in line.invoice_lines
            if invoice_line.move_id.state != "cancel"
            and invoice_line.move_id != current_invoice
        )

    def _edit_check_composition(self, sale_lines, downpayment_lines, current_invoice):
        composition_errors = []
        precision = self.env["decimal.precision"].precision_get(
            "Product Unit of Measure"
        )
        for line in sale_lines:
            quantity = self._edit_quantity_invoiced_elsewhere(line, current_invoice)
            if tools.float_compare(quantity, 0, precision_digits=precision) > 0:
                other_moves = line.invoice_lines.move_id.filtered(
                    lambda m: m.state != "cancel"
                    and m.move_type != "out_refund"
                    and m != current_invoice
                )
                composition_errors.append(
                    {
                        "type": "/errors/folio-line-already-invoiced",
                        "title": _("Folio line already invoiced"),
                        "detail": _("Folio line %s is already included in invoice %s.")
                        % (line.id, max(other_moves.ids)),
                    }
                )
        for line in downpayment_lines:
            # The down-payment invoice adds one and each invoice that deducts it
            # takes one off, so nothing is left once it is deducted or refunded.
            quantity = self._edit_quantity_invoiced_elsewhere(line, current_invoice)
            if tools.float_compare(quantity, 0, precision_digits=precision) <= 0:
                composition_errors.append(
                    {
                        "type": "/errors/downpayment-not-available",
                        "title": _("Down payment not available"),
                        "detail": _(
                            "Down payment %s is already deducted in another "
                            "invoice or refunded."
                        )
                        % ", ".join(line._get_downpayment_invoices().mapped("name")),
                    }
                )
        if composition_errors:
            self._raise_problem(
                422,
                "/errors/invoice-composition-invalid",
                _("Invalid invoice composition"),
                _("Some folio lines cannot be invoiced."),
                errors=composition_errors,
            )

    @staticmethod
    def _edit_build_lines_to_invoice(payload, sale_lines, downpayment_lines):
        lines_to_invoice = {fl.id: fl.quantity for fl in payload.folioLines}
        for dp in downpayment_lines:
            lines_to_invoice[dp.id] = dp.qty_to_invoice or 1
        # Include sections and notes referenced by the regular sale lines
        # so the resulting invoice keeps its structure.
        section_ids = sale_lines.mapped("section_id")
        for section in section_ids:
            lines_to_invoice.setdefault(section.id, 0)
        sections_in_scope = section_ids | sale_lines.filtered(
            lambda r: r.display_type == "line_section"
        )
        notes = sale_lines.folio_id.sale_line_ids.filtered(
            lambda r: r.display_type == "line_note"
            and r.section_id in sections_in_scope
        )
        for note in notes:
            lines_to_invoice.setdefault(note.id, 0)
        return lines_to_invoice

    def _edit_compute_invoice_vals(
        self, payload, sale_lines, downpayment_lines, partner
    ):
        lines_to_invoice = self._edit_build_lines_to_invoice(
            payload, sale_lines, downpayment_lines
        )
        descriptions = {fl.id: fl.description for fl in payload.folioLines}
        folios = sale_lines.folio_id.with_context(
            **{FOLIO_INVOICE_LINE_DESCRIPTIONS_CTX: descriptions}
        )
        try:
            vals_list = folios.get_invoice_vals_list(
                final=True,
                lines_to_invoice=lines_to_invoice,
                partner_invoice_id=partner.id,
            )
        except UserError as e:
            self._raise_problem(
                422,
                "/errors/invoice-creation-failed",
                _("Invoice creation failed"),
                str(e),
            )
        if not vals_list:
            self._raise_problem(
                422,
                "/errors/invoice-creation-failed",
                _("Invoice creation failed"),
                _("No invoice could be built from the provided composition."),
            )
        # There is one item per folio: merge them, as _create_invoices does.
        vals_list = folios._get_group_vals_list(vals_list)
        if len(vals_list) > 1:
            self._raise_problem(
                422,
                "/errors/multiple-invoices-created",
                _("Multiple invoices created"),
                _(
                    "The provided composition could not be grouped into a single "
                    "invoice (different currency or company)."
                ),
            )
        vals = vals_list[0]
        # The section of the down payments shares its sequence with the first
        # line of the folio: number the lines in the order they were built.
        for sequence, (_command, _id, line_vals) in enumerate(
            vals["invoice_line_ids"], start=1
        ):
            line_vals["sequence"] = sequence
        return vals

    def _edit_draft_invoice(
        self, invoice, payload, sale_lines, downpayment_lines, partner
    ):
        folios_changed = sale_lines.folio_id != invoice.folio_ids
        # Release the quantity held by this draft before recomputing the
        # composition, so folio lines fully invoiced by this very draft can be
        # re-invoiced (otherwise their qty_to_invoice is 0 at compute time and
        # the rewritten invoice ends up empty).
        invoice.invoice_line_ids.unlink()
        vals = self._edit_compute_invoice_vals(
            payload, sale_lines, downpayment_lines, partner
        )
        write_vals = {
            "partner_id": partner.id,
            "invoice_date": payload.invoiceDate,
            "narration": payload.narration,
            "invoice_line_ids": vals["invoice_line_ids"],
        }
        if payload.invoiceDateDue:
            write_vals["invoice_date_due"] = payload.invoiceDateDue
        if folios_changed:
            # These fields name the folios of the invoice.
            for field in ("ref", "invoice_origin", "payment_reference"):
                write_vals[field] = vals[field]
        invoice.write(write_vals)
        return invoice

    def _reverse_invoice_move(self, invoice, reason=None, cancel=True):
        """Create the credit note that reverses `invoice` and return it.

        With cancel=True the credit note is posted and reconciled against the
        original (full reversal). With cancel=False it is created in draft and
        left untouched, so callers wanting it posted must post it explicitly.
        The `ref` mirrors the account.move.reversal wizard, optionally carrying
        the cancellation reason.
        """
        reversal_date = fields.Date.context_today(invoice)
        ref = (
            _(
                "Reversal of: %(move_name)s, %(reason)s",
                move_name=invoice.name,
                reason=reason,
            )
            if reason
            else _("Reversal of: %s", invoice.name)
        )
        return invoice._reverse_moves(
            default_values_list=[
                {
                    "ref": ref,
                    "date": reversal_date,
                    "invoice_date": reversal_date,
                    "invoice_date_due": reversal_date,
                    "journal_id": invoice.journal_id.id,
                }
            ],
            cancel=cancel,
        )

    def _cancel_posted_invoice(self, invoice, reason=None):
        """Cancel a posted invoice with a credit note, returning the credit note.

        An unpaid invoice is fully reversed: the credit note is reconciled
        against the original, leaving it reversed. An invoice that already has
        payments is left untouched with its payments; the credit note is posted
        and left open as a refund owed to the customer (it is not reconciled
        against the original).
        """
        has_payments = invoice.payment_state in ("paid", "in_payment", "partial")
        credit_note = self._reverse_invoice_move(
            invoice, reason=reason, cancel=not has_payments
        )
        if has_payments:
            credit_note.action_post()
        return credit_note

    def _edit_replacement_invoice_date(self, invoice, payload):
        """Return the date the replacement of a posted invoice keeps, if any.

        The client sends back the date it loaded from the original, so a date
        equal to the original one is not a choice of the user. Copying it
        would date the replacement before the refund that precedes it, which
        breaks the chronology of the journal. Such a replacement stays
        undated and takes the current date when it is validated. A date the
        user did change is kept, as long as it is not earlier than the refund.
        """
        requested = payload.invoiceDate
        if not requested or requested == invoice.invoice_date:
            return None
        refund_date = fields.Date.context_today(invoice)
        if requested < refund_date:
            self._raise_problem(
                422,
                "/errors/invoice-date-before-refund",
                _("Invoice date before the refund"),
                _(
                    "The corrected invoice cannot be dated %(date)s: the "
                    "refund of the original is dated %(refund_date)s and the "
                    "invoice that replaces it cannot be earlier.",
                    date=format_date(self.env, requested),
                    refund_date=format_date(self.env, refund_date),
                ),
            )
        return requested

    def _edit_posted_invoice(
        self, invoice, payload, sale_lines, downpayment_lines, partner
    ):
        invoice_date = self._edit_replacement_invoice_date(invoice, payload)
        receivable_lines = invoice.line_ids.filtered(
            lambda line: line.account_id.account_type
            in ("asset_receivable", "liability_payable")
        )
        receivable_lines.remove_move_reconcile()
        self._reverse_invoice_move(invoice)
        vals = self._edit_compute_invoice_vals(
            payload, sale_lines, downpayment_lines, partner
        )
        if invoice_date:
            vals["invoice_date"] = invoice_date
            vals["date"] = invoice_date
        # Same rule as the invoice date: the due date of the original is not
        # carried over, the replacement computes its own.
        due_date = payload.invoiceDateDue
        if due_date and due_date != invoice.invoice_date_due:
            vals["invoice_date_due"] = due_date
        vals["narration"] = payload.narration
        vals["replaces_invoice_id"] = invoice.id
        try:
            new_invoice = self.env["account.move"].sudo().create(vals)
        except UserError as e:
            self._raise_problem(
                422,
                "/errors/invoice-creation-failed",
                _("Invoice creation failed"),
                str(e),
            )
        return new_invoice

    def _validate_contact(self, pms_property_id: int, contact_id: int):
        partner = self.env["res.partner"].sudo().browse(contact_id)
        if not partner.exists():
            return JSONResponse(
                status_code=404,
                content={
                    "type": "/errors/not-found",
                    "title": _("Not found"),
                    "status": 404,
                    "detail": _("Contact not found."),
                },
                media_type="application/problem+json",
            )
        pms_property = self.env["pms.property"].sudo().browse(pms_property_id)
        if not pms_property.exists():
            return JSONResponse(
                status_code=404,
                content={
                    "type": "/errors/not-found",
                    "title": _("Not found"),
                    "status": 404,
                    "detail": _("Property not found."),
                },
                media_type="application/problem+json",
            )
        errors = self._get_contact_validation_errors(partner, pms_property)
        if errors:
            return JSONResponse(
                status_code=422,
                content={
                    "type": "/errors/invoicing-validation-failed",
                    "title": _("Invoicing validation failed"),
                    "status": 422,
                    "detail": _("Contact does not meet invoicing requirements."),
                    "errors": errors,
                },
                media_type="application/problem+json",
            )
        return Response(status_code=204)

    def _get_contact_validation_errors(self, partner, pms_property) -> list[dict]:
        """Return RFC 9457 ProblemDetailItem dicts for each validation failure.

        Override in localization modules to add country-specific checks.
        """
        errors = []
        errors.extend(self._check_fiscal_id(partner, pms_property))
        return errors

    def _check_fiscal_id(self, partner, pms_property) -> list[dict]:
        """Check fiscal identification. Override in localizations.

        Base implementation requires a VAT number.
        """
        if not partner.vat:
            return [
                {
                    "type": "/errors/missing-fiscal-id",
                    "title": _("Missing fiscal identification number"),
                    "detail": _(
                        "The contact has no fiscal identification number" " configured."
                    ),
                }
            ]
        return []

    def _price_excluded_taxes_problem(self, taxes):
        """Return an RFC 9457 problem if any tax is not included in the price.

        The whole invoicing flow assumes price-included taxes. A tax configured
        as price-excluded is a setup error we refuse to invoice against rather
        than silently produce wrong totals. Returns the built problem dict so
        each router can raise it with its own problem subclass, or None when
        every tax is price-included. Shared by the create and edit flows.
        """
        if not taxes.filtered(lambda t: not t.price_include):
            return None
        return build_problem(
            422,
            "/errors/taxes-price-excluded",
            _("Taxes not included in price"),
            _(
                "Taxes are configured as not included in the price. Contact "
                "support to configure them correctly."
            ),
        )

    def _simplified_limit_problem(self, sale_lines, quantities, pms_property):
        """Return an RFC 9457 problem if a simplified invoice exceeds its limit.

        `quantities` maps the id of each sale line to the quantity to invoice.
        Returns None when the total is within the limit of the property.
        Shared by the create and edit flows.
        """
        limit = pms_property.max_amount_simplified_invoice
        if not limit:
            return None
        invoice_total = sum(
            quantities[line.id] * line.price_reduce_taxinc for line in sale_lines
        )
        if invoice_total <= limit:
            return None
        return build_problem(
            422,
            "/errors/simplified-invoice-limit-exceeded",
            _("Simplified invoice limit exceeded"),
            _(
                "The invoice total exceeds the simplified invoice limit "
                "configured for this property."
            ),
            invoiceTotal=round(invoice_total, 2),
            simplifiedInvoiceLimit=limit,
        )

    # -- Invoice report helpers --

    @staticmethod
    def _has_report_filters(filters):
        return any(v is not None for v in filters.__dict__.values())

    def _resolve_report_invoices(
        self, filters, ids, max_records=INVOICE_REPORT_MAX_RECORDS
    ):
        if ids and self._has_report_filters(filters):
            return JSONResponse(
                status_code=400,
                content={
                    "type": "/errors/mutually-exclusive-params",
                    "title": _("Mutually exclusive parameters"),
                    "status": 400,
                    "detail": _(
                        "Cannot specify both 'ids' and filter parameters. "
                        "Use one or the other."
                    ),
                },
                media_type="application/problem+json",
            ), None
        if ids:
            domain = [("id", "in", ids)]
            context = None
        else:
            domain = filters.to_odoo_domain(self.env)
            context = filters.to_odoo_context(self.env)
        count = (
            self.model_adapter.count(domain)
            if context is None
            else self.model_adapter.count(domain, context=context)
        )
        if count > max_records:
            return JSONResponse(
                status_code=400,
                content={
                    "type": "/errors/record-limit-exceeded",
                    "title": _("Record limit exceeded"),
                    "status": 400,
                    "detail": _(
                        "The export requested %s records, "
                        "but the maximum allowed is %s."
                    )
                    % (count, max_records),
                    "requestedCount": count,
                    "maxAllowed": max_records,
                },
                media_type="application/problem+json",
            ), None
        invoices = (
            self.model_adapter.search(domain)
            if context is None
            else self.model_adapter.search(domain, context=context)
        )
        return None, invoices

    def _generate_report(self, report_format, filters, ids):
        error, invoices = self._resolve_report_invoices(filters, ids)
        if error is not None:
            return error
        if report_format == ReportFormatEnum.xlsx:
            return self._render_invoice_xlsx(invoices)
        return self._render_invoice_pdf(invoices)

    def _validate_invoice(self, record_id):
        try:
            invoice = self.get(record_id)
        except MissingError:
            return JSONResponse(
                status_code=404,
                content={
                    "type": "/errors/not-found",
                    "title": _("Not found"),
                    "status": 404,
                    "detail": _("Invoice not found."),
                },
                media_type="application/problem+json",
            )
        if invoice.state != "draft":
            return JSONResponse(
                status_code=400,
                content={
                    "type": "/errors/invoice-not-draft",
                    "title": _("Invoice not in draft state"),
                    "status": 400,
                    "detail": _('Invoice %s is in state "%s" and cannot be validated.')
                    % (invoice.name, invoice.state),
                },
                media_type="application/problem+json",
            )
        try:
            # Savepoint so a failed posting does not leave the move partially
            # posted: action_post() writes and flushes before its constraints
            # run, so without rollback the partial state would be committed
            # even though we return an error to the caller.
            with self.env.cr.savepoint():
                invoice.action_post()
        except UserError as e:
            return JSONResponse(
                status_code=400,
                content={
                    "type": "/errors/validation-error",
                    "title": _("Validation error"),
                    "status": 400,
                    "detail": str(e),
                },
                media_type="application/problem+json",
            )
        return InvoiceSummary.from_account_move(invoice)

    @staticmethod
    def _parse_payment_composite_id(composite_id):
        """Return the int payment id from 'payment_{id}', or raise 422."""
        match = _PAYMENT_ID_RE.match(composite_id or "")
        if not match:
            PmsApiInvoiceRouterHelper._raise_problem(
                422,
                "/errors/invalid-reconciliation-id",
                _("Invalid reconciliation id"),
                _("Reconciliation id '%s' is malformed. Expected 'payment_{id}'.")
                % composite_id,
            )
        return int(match.group(1))

    def _get_reconciliation_partials(self, invoice, payment):
        invoice_recv = invoice.line_ids.filtered(
            lambda line: line.account_id.account_type
            in ("asset_receivable", "liability_payable")
        )
        payment_recv = payment.move_id.line_ids.filtered(
            lambda line: line.account_id.account_type
            in ("asset_receivable", "liability_payable")
        )
        partials = invoice_recv.matched_debit_ids.filtered(
            lambda p: p.debit_move_id in payment_recv
        ) | invoice_recv.matched_credit_ids.filtered(
            lambda p: p.credit_move_id in payment_recv
        )
        return invoice_recv, payment_recv, partials

    def _create_reconciliation(self, invoice_id, payload):
        try:
            invoice = self.get(invoice_id)
        except MissingError:
            return JSONResponse(
                status_code=404,
                content={
                    "type": "/errors/invoice-not-found",
                    "title": _("Invoice not found"),
                    "status": 404,
                    "detail": _("Invoice not found."),
                },
                media_type="application/problem+json",
            )
        try:
            # Savepoint so a reconcile() that mutates (creates partials /
            # exchange-diff entries) and then raises does not leave a partial
            # reconciliation committed while we return an error to the caller.
            with self.env.cr.savepoint():
                payment_id = self._parse_payment_composite_id(payload.paymentId)
                if invoice.state != "posted" or invoice.payment_state in (
                    "paid",
                    "reversed",
                ):
                    self._raise_problem(
                        409,
                        "/errors/invoice-not-editable",
                        _("Invoice not editable"),
                        _("The invoice state does not allow new reconciliations."),
                    )
                payment = (
                    self.env["account.payment"]
                    .sudo()
                    .search(
                        [
                            ("id", "=", payment_id),
                            ("company_id", "=", invoice.company_id.id),
                        ],
                        limit=1,
                    )
                )
                if not payment:
                    self._raise_problem(
                        404,
                        "/errors/payment-not-found",
                        _("Payment not found"),
                        _("Payment %s not found.") % payment_id,
                    )
                if invoice.folio_ids:
                    if not (payment.folio_ids & invoice.folio_ids):
                        self._raise_problem(
                            409,
                            "/errors/payment-not-applicable",
                            _("Payment not applicable"),
                            _(
                                "Payment does not belong to any folio of this "
                                "invoice."
                            ),
                        )
                elif (
                    payment.partner_id.commercial_partner_id
                    != invoice.commercial_partner_id
                ):
                    self._raise_problem(
                        409,
                        "/errors/payment-not-applicable",
                        _("Payment not applicable"),
                        _("Payment does not belong to the invoice's customer."),
                    )
                (
                    invoice_recv,
                    payment_recv,
                    partials,
                ) = self._get_reconciliation_partials(invoice, payment)
                if partials:
                    self._raise_problem(
                        409,
                        "/errors/payment-already-reconciled",
                        _("Payment already reconciled"),
                        _("Payment %s is already reconciled with invoice %s.")
                        % (payment.id, invoice.id),
                    )
                if not invoice_recv or not payment_recv:
                    self._raise_problem(
                        409,
                        "/errors/payment-not-applicable",
                        _("Payment not applicable"),
                        _("Payment is not in a reconcilable state."),
                    )
                try:
                    (invoice_recv + payment_recv).filtered(
                        lambda line: not line.reconciled
                    ).reconcile()
                except UserError as e:
                    self._raise_problem(
                        409,
                        "/errors/payment-not-applicable",
                        _("Payment not applicable"),
                        str(e),
                    )
        except _ApiProblem as problem:
            return problem.response
        # Reconciling updated payment_state/amount_residual on the stored
        # record; drop the stale cache so the response reflects the new state.
        invoice.invalidate_recordset()
        return InvoiceDetail.from_account_move(invoice)

    def _delete_reconciliation(self, invoice_id, reconciliation_id):
        try:
            invoice = self.get(invoice_id)
        except MissingError:
            return JSONResponse(
                status_code=404,
                content={
                    "type": "/errors/invoice-not-found",
                    "title": _("Invoice not found"),
                    "status": 404,
                    "detail": _("Invoice not found."),
                },
                media_type="application/problem+json",
            )
        try:
            payment_id = self._parse_payment_composite_id(reconciliation_id)
            if invoice.state != "posted":
                self._raise_problem(
                    409,
                    "/errors/invoice-not-editable",
                    _("Invoice not editable"),
                    _("The invoice state does not allow undoing reconciliations."),
                )
            payment = (
                self.env["account.payment"]
                .sudo()
                .search(
                    [
                        ("id", "=", payment_id),
                        ("company_id", "=", invoice.company_id.id),
                    ],
                    limit=1,
                )
            )
            if not payment:
                self._raise_problem(
                    404,
                    "/errors/reconciliation-not-found",
                    _("Reconciliation not found"),
                    _("No reconciliation exists between invoice %s and payment %s.")
                    % (invoice.id, payment_id),
                )
            _invoice_recv, _payment_recv, partials = self._get_reconciliation_partials(
                invoice, payment
            )
            if not partials:
                self._raise_problem(
                    404,
                    "/errors/reconciliation-not-found",
                    _("Reconciliation not found"),
                    _("No reconciliation exists between invoice %s and payment %s.")
                    % (invoice.id, payment.id),
                )
            partials.unlink()
        except _ApiProblem as problem:
            return problem.response
        # Undoing the reconciliation updated payment_state/amount_residual on
        # the stored record; drop the stale cache before serializing.
        invoice.invalidate_recordset()
        return InvoiceDetail.from_account_move(invoice)

    def _get_reconcilable_payments(self, invoice_id):
        try:
            invoice = self.get(invoice_id)
        except MissingError:
            return JSONResponse(
                status_code=404,
                content={
                    "type": "/errors/not-found",
                    "title": _("Not found"),
                    "status": 404,
                    "detail": _("Invoice not found."),
                },
                media_type="application/problem+json",
            )
        if invoice.state != "posted":
            return []
        pay_term_lines = invoice.line_ids.filtered(
            lambda line: line.account_id.account_type
            in ("asset_receivable", "liability_payable")
        )
        if not pay_term_lines:
            return []
        domain = [
            ("account_id", "in", pay_term_lines.account_id.ids),
            ("parent_state", "=", "posted"),
            ("reconciled", "=", False),
            "|",
            ("amount_residual", "!=", 0.0),
            ("amount_residual_currency", "!=", 0.0),
            ("payment_id", "!=", False),
        ]
        if invoice.is_inbound():
            domain.append(("balance", "<", 0.0))
        else:
            domain.append(("balance", ">", 0.0))
        folio_ids = invoice.folio_ids.ids
        if folio_ids:
            domain.append(("folio_ids", "in", folio_ids))
        else:
            domain.append(("partner_id", "=", invoice.commercial_partner_id.id))
        lines = self.env["account.move.line"].sudo().search(domain)
        items = []
        for line in lines:
            payment = line.payment_id
            pay_currency = payment.currency_id or payment.company_id.currency_id
            available_currency = abs(line.amount_residual_currency)
            available_company = abs(line.amount_residual)
            if pay_currency.is_zero(available_currency):
                continue
            items.append(
                ReconcilablePayment.from_account_payment(
                    payment, available_currency, available_company
                )
            )
        return items

    # -- Invoice email template (GET /invoices/{id}/email-template) --

    def _resolve_email_template_lang(self, invoice):
        """Language to render the template in when none is requested.

        Falls back from the invoice contact to the establishment's company,
        then to the instance default.
        """
        return (
            invoice.partner_id.lang
            or invoice.pms_property_id.company_id.partner_id.lang
            or get_lang(self.env).code
        )

    def _get_email_template(self, invoice_id, lang=None):
        try:
            invoice = self.get(invoice_id)
        except MissingError:
            return JSONResponse(
                status_code=404,
                content={
                    "type": "/errors/not-found",
                    "title": _("Not found"),
                    "status": 404,
                    "detail": _("Invoice not found."),
                },
                media_type="application/problem+json",
            )
        if lang is not None:
            if not self.env["res.lang"].search_count(
                [("code", "=", lang), ("active", "=", True)]
            ):
                return JSONResponse(
                    status_code=422,
                    content={
                        "type": "/errors/invalid-language",
                        "title": _("Invalid language"),
                        "status": 422,
                        "detail": _("The requested language is not configured."),
                        "field": "lang",
                    },
                    media_type="application/problem+json",
                )
        else:
            lang = self._resolve_email_template_lang(invoice)
        # Render the two previewed fields directly instead of generate_email,
        # which would also render the PDF report attachment. compute_lang routes
        # through _classify_per_lang, where template substitution hooks in.
        template = (
            self.env.ref(invoice._get_mail_template())
            .sudo()
            .with_context(template_preview_lang=lang)
        )
        subject = template._render_field("subject", [invoice.id], compute_lang=True)[
            invoice.id
        ]
        body = template._render_field(
            "body_html", [invoice.id], compute_lang=True, post_process=True
        )[invoice.id]
        return EmailTemplate(subject=subject or "", body=body or "")

    # -- Invoice email send (POST /invoices/{id}/emails) --

    def _resolve_email_contacts(self, contact_ids):
        if not contact_ids:
            return self.env["res.partner"]
        ids = list(dict.fromkeys(contact_ids))
        partners = self.env["res.partner"].sudo().browse(ids).exists()
        missing = set(ids) - set(partners.ids)
        if missing:
            self._raise_problem(
                422,
                "/errors/contact-not-found",
                _("Contact not found"),
                _("Some recipients could not be found."),
                missingContactIds=sorted(missing),
            )
        # Delivery silently skips a contact with no valid email.
        without_email = partners.filtered(
            lambda partner: not tools.email_normalize_all(partner.email)
        )
        if without_email:
            self._raise_problem(
                422,
                "/errors/contact-without-email",
                _("Contact without email"),
                _("Some recipients have no valid email address."),
                contactIdsWithoutEmail=sorted(without_email.ids),
            )
        return partners

    def _resolve_free_emails(self, addresses):
        valid, invalid = [], []
        for address in addresses:
            normalized = tools.email_normalize(address)
            if normalized:
                valid.append(normalized)
            else:
                invalid.append(address)
        if invalid:
            self._raise_problem(
                422,
                "/errors/invalid-email",
                _("Invalid email address"),
                _("One or more email addresses are not valid."),
                invalidEmailAddresses=invalid,
            )
        return list(dict.fromkeys(valid))

    def _build_invoice_mail(self, invoice, payload, partners, free_emails):
        template = self.env.ref(invoice._get_mail_template()).sudo()
        # generate_email always renders the report PDF and the template
        # attachments (regardless of the requested fields), which is what the
        # outgoing email must carry. subject/body come from the front, so only
        # email_from is requested; attachments come for free.
        rendered = template.generate_email(invoice.id, ["email_from"])
        attachment_ids = list(rendered.get("attachment_ids", []))
        attachments = self.env["ir.attachment"].sudo()
        for name, content in rendered.get("attachments", []):
            attachment_ids.append(
                attachments.create(
                    {
                        "name": name,
                        "datas": content,
                        "type": "binary",
                        "res_model": "account.move",
                        "res_id": invoice.id,
                    }
                ).id
            )
        return (
            self.env["mail.mail"]
            .sudo()
            .create(
                {
                    "subject": payload.subject,
                    "body_html": tools.html_sanitize(payload.body),
                    "email_from": rendered.get("email_from")
                    or invoice.company_id.partner_id.email_formatted,
                    "author_id": self.env.user.partner_id.id,
                    "model": "account.move",
                    "res_id": invoice.id,
                    "message_type": "email",
                    "recipient_ids": [Command.set(partners.ids)],
                    "email_to": ", ".join(free_emails) or False,
                    "attachment_ids": [Command.set(attachment_ids)],
                    "auto_delete": False,
                }
            )
        )

    def _send_email(self, invoice_id, payload):
        try:
            invoice = self.get(invoice_id)
        except MissingError:
            return JSONResponse(
                status_code=404,
                content={
                    "type": "/errors/not-found",
                    "title": _("Not found"),
                    "status": 404,
                    "detail": _("Invoice not found."),
                },
                media_type="application/problem+json",
            )
        try:
            partners = self._resolve_email_contacts(payload.contactIds)
            free_emails = self._resolve_free_emails(payload.emailAddresses)
            if not partners and not free_emails:
                self._raise_problem(
                    422,
                    "/errors/no-recipients",
                    _("No recipients"),
                    _("At least one recipient is required."),
                )
            mail = self._build_invoice_mail(invoice, payload, partners, free_emails)
            try:
                mail.send(raise_exception=True)
            except (MailDeliveryException, smtplib.SMTPServerDisconnected) as error:
                # An unreachable server raises before the mail is marked
                # failed; left outgoing, the mail queue would send it later.
                mail.write({"state": "exception", "failure_reason": str(error)})
            # The mail is only marked sent once the server accepted it.
            if mail.state != "sent":
                self._raise_problem(
                    502,
                    "/errors/email-delivery-failed",
                    _("Email delivery failed"),
                    _(
                        "The outgoing mail server rejected the message or "
                        "could not be reached."
                    ),
                )
        except _ApiProblem as problem:
            return problem.response
        return Response(status_code=204)

    def _get_invoice_share_url(self, record_id):
        try:
            invoice = self.get(record_id)
        except MissingError:
            return JSONResponse(
                status_code=404,
                content={
                    "type": "/errors/not-found",
                    "title": _("Not found"),
                    "status": 404,
                    "detail": _("Invoice not found."),
                },
                media_type="application/problem+json",
            )
        if invoice.state == "draft":
            relative_url = invoice.get_proforma_portal_url()
        else:
            relative_url = invoice.get_portal_url()
        base_url = self.env["ir.config_parameter"].sudo().get_param("web.base.url")
        return ShareUrl(url=base_url + relative_url)

    def _get_invoice_pdf(self, record_id):
        try:
            invoice = self.get(record_id)
        except MissingError:
            return JSONResponse(
                status_code=404,
                content={
                    "type": "/errors/not-found",
                    "title": _("Not found"),
                    "status": 404,
                    "detail": _("Invoice not found."),
                },
                media_type="application/problem+json",
            )
        content, _report_type = (
            self.env["ir.actions.report"]
            .sudo()
            ._render_qweb_pdf("account.account_invoices", [invoice.id])
        )
        filename = invoice._get_report_attachment_filename()
        return Response(
            content=content,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
            },
        )

    def _get_invoices_pdf(self, filters, ids):
        error, invoices = self._resolve_report_invoices(
            filters, ids, max_records=INVOICE_PDF_REPORT_MAX_RECORDS
        )
        if error is not None:
            return error
        content, _report_type = (
            self.env["ir.actions.report"]
            .sudo()
            ._render_qweb_pdf("account.account_invoices", invoices.ids)
        )
        return Response(
            content=content,
            media_type="application/pdf",
            headers={
                "Content-Disposition": 'attachment; filename="invoices_report.pdf"',
            },
        )

    def _get_invoice_xlsx_report_name(self):
        return "roomdoo_invoices_exporter.invoice_payment_report"

    def _render_invoice_xlsx(self, invoices):
        report_name = self._get_invoice_xlsx_report_name()
        # `report_xlsx._render_xlsx` forces `.sudo(False)` on the report
        # model, so `.sudo()` here would not bypass ACL inside the export.
        content, _report_type = (
            self.env["ir.actions.report"]
            .with_user(SUPERUSER_ID)
            ._render(report_name, invoices.ids)
        )
        return Response(
            content=content,
            media_type=(
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            ),
            headers={
                "Content-Disposition": ('attachment; filename="invoices_report.xlsx"')
            },
        )

    def _render_invoice_pdf(self, invoices):
        return JSONResponse(
            status_code=501,
            content={
                "type": "/errors/not-implemented",
                "title": _("Not implemented"),
                "status": 501,
                "detail": _("PDF report generation is not yet implemented."),
            },
            media_type="application/problem+json",
        )
