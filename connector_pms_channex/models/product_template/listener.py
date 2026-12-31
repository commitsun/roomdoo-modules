# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from odoo.addons.component.core import Component
from odoo.addons.component_event.components.event import skip_if

from ..common.ari import stage_ari

#: What of a board service its rate plans are made of: the title, what they
#: say is included, and whether the board service is sold here at all.
_RATE_PLAN_FIELDS = {
    "name",
    "channex_meal_type",
    "is_board_service",
    "pms_property_ids",
    "active",
}


#: What prices a product where no pricelist item does, which rules of a
#: category price it, and which guests a board service charges, children
#: included.
_PRICE_FIELDS = {"list_price", "categ_id", "per_person", "attribute_line_ids"}


class ChannelChannexProductTemplateListener(Component):
    """Keeps the rate plans of a board service in step with it, and their
    prices with what prices a board service or a room where no pricelist item
    does."""

    _name = "channel.channex.product.template.listener"
    _inherit = "base.connector.listener"
    _apply_on = "product.template"

    @skip_if(lambda self, record, **kwargs: self.no_connector_export(record))
    def on_record_write(self, record, fields=None):
        if _PRICE_FIELDS & set(fields or ()):
            self._stage_prices(record)
        if not _RATE_PLAN_FIELDS & set(fields or ()):
            return
        if not record.is_board_service and "is_board_service" not in fields:
            return
        # As superuser: anyone editing a product can get here, and the
        # backends are for connector managers to see.
        self.env["channel.channex.backend"].sudo().search(
            []
        )._channex_schedule_rate_plans()

    def _stage_prices(self, record):
        if record.is_board_service:
            stage_ari(self.env, "restrictions", (None, None, None, record.id))
            # What a child adds to it is part of the children fee.
            self.env["channel.channex.backend"].sudo().search(
                []
            )._channex_schedule_rate_plans()
            return
        # Archived ones too: pms goes on pricing from an archived room type the
        # ones derived from it.
        room_types = (
            self.env["pms.room.type"]
            .with_context(active_test=False)
            .search([("product_id.product_tmpl_id", "=", record.id)])
            .with_env(self.env)
        )
        # The room types priced from these ones, at any level, move with them
        # on the nights no item prices them: published again too (only what
        # differs goes).
        room_types |= room_types._channex_price_derivation_descendants()
        room_types._channex_stage_restrictions()
