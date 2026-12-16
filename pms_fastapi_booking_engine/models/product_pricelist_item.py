# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo import models

from .product_pricelist import engine_pricing


class ProductPricelistItem(models.Model):
    _inherit = "product.pricelist.item"

    def _compute_derived_room_type_price(
        self, product, quantity, uom, date, target_currency, **kwargs
    ):
        """While the booking engine prices, look the room type up only for the
        products of the room types deriving their price: the board services
        and taxes priced with no rule are not, night after night."""
        pricing = engine_pricing.get()
        if pricing is not None and (
            product._name != "product.product"
            or product.id not in pricing.derived_product_ids
        ):
            return None
        return super()._compute_derived_room_type_price(
            product, quantity, uom, date, target_currency, **kwargs
        )
