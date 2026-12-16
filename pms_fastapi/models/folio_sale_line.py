from odoo import api, fields, models

FOLIO_INVOICE_LINE_DESCRIPTIONS_CTX = "folio_invoice_line_descriptions"


class FolioSaleLine(models.Model):
    _inherit = "folio.sale.line"

    amount_to_invoice = fields.Monetary(
        help="Remaining amount to invoice on the folio line (taxes included)",
        compute="_compute_amount_to_invoice",
        compute_sudo=True,
    )

    @api.depends("qty_to_invoice", "price_reduce", "tax_ids", "product_uom_qty")
    def _compute_amount_to_invoice(self):
        for line in self:
            if not line.qty_to_invoice:
                line.amount_to_invoice = 0.0
                continue
            taxes = line.tax_ids.compute_all(
                line.price_reduce,
                currency=line.currency_id,
                quantity=line.qty_to_invoice,
                product=line.product_id,
                partner=line.folio_id.partner_id,
            )
            line.amount_to_invoice = taxes["total_included"]

    def _get_downpayment_invoices(self):
        """Return the invoices that charged these down-payment lines.

        A down-payment line is also linked to the invoices that deduct it and
        to the refunds of any of them, which are left out.
        """
        return self.filtered("is_downpayment").invoice_lines.move_id.filtered(
            lambda move: move.move_type == "out_invoice"
            and not move.reversed_entry_id
            and move._is_downpayment()
        )

    def _prepare_invoice_line(self, qty=False, invoice_fpos=None, **optional_values):
        res = super()._prepare_invoice_line(
            qty=qty, invoice_fpos=invoice_fpos, **optional_values
        )
        descriptions = self.env.context.get(FOLIO_INVOICE_LINE_DESCRIPTIONS_CTX) or {}
        description = descriptions.get(self.id)
        if description is not None:
            res["name"] = description
            res["name_changed_by_user"] = True
        return res
