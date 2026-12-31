from odoo import fields, models


class AccountJournal(models.Model):
    _inherit = "account.journal"

    invoicexpress_receipt_if_paid = fields.Boolean(
        string="Invoice-receipt if paid",
        help="For journals that issue InvoiceXpress invoices (FT): when the "
        "invoice is fully paid once the folio payments have been reconciled "
        "at validation, InvoiceXpress issues an invoice-receipt (FR) instead. "
        "Untick it to issue an invoice for everything.",
    )
