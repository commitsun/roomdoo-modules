from odoo import api, fields, models


class McpServerLog(models.Model):
    _inherit = "mcp.server.log"
    _order = "date desc, id desc"

    tool_name = fields.Char(index=True, readonly=True)
    user_id = fields.Many2one(
        "res.users",
        compute="_compute_user_id",
        store=True,
        index=True,
        string="User",
    )
    duration_ms = fields.Integer(string="Duration (ms)", readonly=True)

    @api.depends("server_key_id.user_id", "oauth_token_id.user_id")
    def _compute_user_id(self):
        for log in self:
            log.user_id = log.server_key_id.user_id or log.oauth_token_id.user_id
