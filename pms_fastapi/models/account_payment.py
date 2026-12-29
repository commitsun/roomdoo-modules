from odoo import api, fields, models


class AccountPayment(models.Model):
    _inherit = "account.payment"

    pms_api_transaction_type = fields.Selection(
        selection=[
            ("customer_inbound", "Customer Payment"),
            ("customer_outbound", "Customer Refund"),
            ("supplier_outbound", "Supplier Payment"),
            ("supplier_inbound", "Supplier Refund"),
            ("internal_transfer", "Internal Transfer"),
        ],
        string="PMS API Transaction Type",
        help="Transaction type for PMS API",
        compute="_compute_pms_api_transaction_type",
    )

    # See pms.payment.refund.line: provisional refund-tracking, to review.
    refund_breakdown_ids = fields.One2many(
        comodel_name="pms.payment.refund.line",
        inverse_name="refund_payment_id",
        string="Refund Breakdown",
        help="Per-payment breakdown of the payments this refund covers.",
    )
    origin_refund_line_ids = fields.One2many(
        comodel_name="pms.payment.refund.line",
        inverse_name="origin_payment_id",
        string="Refunds Against This Payment",
        help="Refund lines that consume part of this payment.",
    )
    available_refund_amount = fields.Monetary(
        string="Available to Refund",
        currency_field="currency_id",
        compute="_compute_available_refund_amount",
        help="Remaining amount available to refund: original amount minus "
        "previous refunds. Always positive or 0. 0 for anything that is not a "
        "customer payment.",
    )

    @api.depends(
        "amount",
        "pms_api_transaction_type",
        "origin_refund_line_ids.amount",
    )
    def _compute_available_refund_amount(self):
        for payment in self:
            if payment.pms_api_transaction_type != "customer_inbound":
                payment.available_refund_amount = 0.0
                continue
            refunded = sum(payment.origin_refund_line_ids.mapped("amount"))
            currency = payment.currency_id or payment.company_id.currency_id
            available = payment.amount - refunded
            payment.available_refund_amount = max(0.0, currency.round(available))

    @api.depends("payment_type", "partner_type", "paired_internal_transfer_payment_id")
    def _compute_pms_api_transaction_type(self):
        for record in self:
            if record.paired_internal_transfer_payment_id:
                record.pms_api_transaction_type = "internal_transfer"
            elif record.partner_type == "customer":
                if record.payment_type == "inbound":
                    record.pms_api_transaction_type = "customer_inbound"
                else:
                    record.pms_api_transaction_type = "customer_outbound"
            elif record.partner_type == "supplier":
                if record.payment_type == "outbound":
                    record.pms_api_transaction_type = "supplier_outbound"
                else:
                    record.pms_api_transaction_type = "supplier_inbound"
            else:
                record.pms_api_transaction_type = False

    @api.model
    def _pms_create_internal_transfer(
        self, origin_line, destination_line, amount, date, memo=""
    ):
        """Move money from one account of the company to another.

        A transfer is a pair of payments: one leaving the origin journal and
        one entering the destination journal, both against the transfer account
        of the company, pointing at each other and reconciled. Returns the one
        leaving the origin journal."""
        company = origin_line.journal_id.company_id
        common_vals = {
            "amount": amount,
            "date": date,
            "memo": memo,
            "partner_id": company.partner_id.id,
            "partner_type": "customer",
            "destination_account_id": company.transfer_account_id.id,
        }
        outbound = self.create(
            {
                **common_vals,
                "journal_id": origin_line.journal_id.id,
                "payment_method_line_id": origin_line.id,
                "payment_type": "outbound",
                "partner_bank_id": destination_line.journal_id.bank_account_id.id,
            }
        )
        inbound = self.create(
            {
                **common_vals,
                "journal_id": destination_line.journal_id.id,
                "payment_method_line_id": destination_line.id,
                "payment_type": "inbound",
                "paired_internal_transfer_payment_id": outbound.id,
            }
        )
        outbound.paired_internal_transfer_payment_id = inbound
        legs = outbound + inbound
        legs.action_post()
        legs._pms_reconcile_transfer_legs()
        return outbound

    def _pms_reconcile_transfer_legs(self):
        """Reconcile the two legs of a transfer against each other.

        Posting leaves their lines on the transfer account open, and so does
        posting them again after an edition."""
        self.move_id.line_ids.filtered(
            lambda line: line.account_id in self.destination_account_id
            and not line.reconciled
        ).reconcile()
