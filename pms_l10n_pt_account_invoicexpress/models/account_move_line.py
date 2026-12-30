from odoo import models

# compute_all rounds its totals to the currency: taken for this many units,
# the unit price keeps six decimals.
COMPUTE_ALL_QUANTITY = 10000.0


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    def _get_invoicexpress_price_unit(self):
        """Unit price before taxes, which is what InvoiceXpress expects.

        InvoiceXpress adds the tax of the item on top of ``unit_price``: a
        price that already includes it would be taxed twice. The value is not
        rounded here: the items round it once (see account.move).
        """
        price_unit = super()._get_invoicexpress_price_unit()
        included = self.tax_ids.filtered("price_include")
        if not included:
            return price_unit
        if all(tax.amount_type == "percent" for tax in included):
            return price_unit / (1.0 + sum(included.mapped("amount")) / 100.0)
        taxes = self.tax_ids.compute_all(
            price_unit,
            currency=self.currency_id,
            quantity=COMPUTE_ALL_QUANTITY,
            product=self.product_id,
            partner=self.partner_id,
            is_refund=self.move_id.move_type in ("out_refund", "in_refund"),
        )
        return taxes["total_excluded"] / COMPUTE_ALL_QUANTITY
