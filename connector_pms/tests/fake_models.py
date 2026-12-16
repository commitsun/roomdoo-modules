# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo import fields, models


class FakeChannelBackend(models.Model):
    _name = "fake.channel.backend"
    _inherit = "connector.backend"
    _description = "Fake channel backend"

    name = fields.Char()


class FakeChannelBinding(models.Model):
    _name = "fake.channel.binding"
    _inherit = "channel.binding"
    _description = "Fake channel binding"

    odoo_id = fields.Many2one("res.partner", required=True, ondelete="cascade")
    backend_id = fields.Many2one(
        "fake.channel.backend", required=True, ondelete="cascade"
    )
