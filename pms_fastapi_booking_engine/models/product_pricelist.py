# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import datetime
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from odoo import fields, models
from odoo.osv import expression


@dataclass
class EnginePricing:
    """What the booking engine prices a search with, set only while it prices
    it (see the availability helper), never outside.

    The items of the pricelists sold and of their bases, read once for the
    dates priced, the room types deriving their price, and the prices already
    computed with them.
    """

    # Every item read, so that each subset reads its fields at once
    items: Any
    # (pricelist id, date) -> [(item id, product id, template id)], in the order
    # the rules are searched in
    by_night: dict
    # Ids of the products of the room types that derive their price from
    # another room type
    derived_product_ids: frozenset
    prices: dict = field(default_factory=dict)


engine_pricing = ContextVar("booking_engine_pricing", default=None)


class ProductPricelist(models.Model):
    _inherit = "product.pricelist"

    def _compute_price_rule(self, products, qty, uom=None, date=False, **kwargs):
        """While the booking engine prices, compute each product once per
        night and arguments: the base pricelists and the room types deriving
        their price ask again for prices already computed. Each product is
        priced on its own anyway, so splitting a call changes nothing."""
        pricing = engine_pricing.get()
        key_args = self._get_engine_price_key(qty, uom, date, kwargs)
        if pricing is None or len(self) != 1 or key_args is None:
            return super()._compute_price_rule(
                products, qty, uom=uom, date=date, **kwargs
            )
        results = {}
        missing = products.browse()
        for product in products:
            key = (self.id, product._name, product.id, key_args)
            if key in pricing.prices:
                results[product.id] = pricing.prices[key]
            else:
                missing |= product
        if missing:
            computed = super()._compute_price_rule(
                missing, qty, uom=uom, date=date, **kwargs
            )
            for product in missing:
                key = (self.id, product._name, product.id, key_args)
                pricing.prices[key] = results[product.id] = computed[product.id]
        return results

    def _get_engine_price_key(self, qty, uom, date, kwargs):
        """The arguments a price depends on, hashable; None when they cannot be
        told apart safely. The pricelist argument is left out: the price rule
        sets it to the pricelist computing the price before using it."""
        if not kwargs.get("consumption_date"):
            return None
        values = [("qty", qty), ("uom", uom.id if uom else None), ("date", date)]
        for name, value in sorted(kwargs.items()):
            if name == "pricelist":
                continue
            if isinstance(value, models.BaseModel):
                value = (value._name, tuple(value.ids))
            elif isinstance(value, list | set):
                value = tuple(sorted(value))
            if not isinstance(
                value, str | int | float | bool | tuple | datetime.date | type(None)
            ):
                return None
            values.append((name, value))
        return tuple(values)

    def _get_applicable_rules(self, products, date, **kwargs):
        """While the booking engine prices, pick the rules among the items it
        read beforehand instead of searching them, night after night.

        The rules are the same: the domain is the one every module builds, only
        evaluated in memory, on the items of the pricelist whose consumption
        dates cover the night and whose product is one of those priced (or
        none), kept in the order the search would give.
        """
        pricing = engine_pricing.get()
        night = kwargs.get("consumption_date")
        if (
            pricing is None
            or len(self) != 1
            or not night
            or products._name != "product.product"
        ):
            return super()._get_applicable_rules(products, date, **kwargs)
        entries = pricing.by_night.get((self.id, fields.Date.to_date(night)))
        if entries is None:
            return super()._get_applicable_rules(products, date, **kwargs)
        product_ids = set(products.ids)
        template_ids = set(products.product_tmpl_id.ids)
        candidates = pricing.items.browse(
            [
                item_id
                for item_id, product_id, template_id in entries
                if (not product_id or product_id in product_ids)
                and (not template_id or template_id in template_ids)
            ]
        ).with_prefetch(pricing.items._prefetch_ids)
        domain = self._get_applicable_rules_domain(
            products=products, date=date, **kwargs
        )
        return candidates.filtered_domain(self._get_in_memory_domain(domain))

    def _get_in_memory_domain(self, domain):
        """The domain with its parent_of leaves on categories turned into the
        ancestors they match: filtered_domain would run a query for each."""
        result = []
        for leaf in domain:
            is_category_ancestry = expression.is_leaf(leaf) and tuple(leaf[:2]) == (
                "categ_id",
                "parent_of",
            )
            if is_category_ancestry:
                categories = self.env["product.category"].browse(leaf[2])
                ancestor_ids = {
                    int(category_id)
                    for path in categories.mapped("parent_path")
                    for category_id in (path or "").split("/")
                    if category_id
                }
                result.append((leaf[0], "in", sorted(ancestor_ids)))
            else:
                result.append(leaf)
        return result
