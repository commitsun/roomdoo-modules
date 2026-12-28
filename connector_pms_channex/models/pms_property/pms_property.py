# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from odoo import fields, models


class PmsProperty(models.Model):
    _name = "pms.property"
    _inherit = "pms.property"

    channel_channex_bind_ids = fields.One2many(
        comodel_name="channel.channex.pms.property",
        inverse_name="odoo_id",
        string="Channel Channex Bindings",
    )

    def _channel_inventory_agencies(self):
        """The agencies mapped to the Channex channels of this property, which
        get the caps of their agency as availability rules."""
        agencies = super()._channel_inventory_agencies()
        channels = (
            self.env["channel.channex.channel"]
            .sudo()
            .search([("backend_id.pms_property_id", "=", self.id)])
        )
        return agencies | channels.agency_id
