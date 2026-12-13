from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from odoo.addons.base.models.res_partner import _tz_get


class BookaiSite(models.Model):
    """Generic scope of BookAI where there is no PMS.

    In a PMS instance, ``pms.property`` plays this role. Here a site is a
    plain record (for example the company itself) so that agents, documents,
    executions and usage keep a scope with the same field names the backend
    already reads.
    """

    _name = "bookai.site"
    _description = "BooKAI Site"
    _order = "name, id"

    name = fields.Char(required=True)
    code = fields.Char(
        required=True,
        help="Short unique code of the site, used by the backend.",
    )
    active = fields.Boolean(default=True)
    tz = fields.Selection(
        _tz_get,
        string="Timezone",
        default=lambda self: self.env.user.tz or "Europe/Madrid",
    )
    email = fields.Char()
    phone = fields.Char()
    bookai_mode = fields.Selection(
        [
            ("disabled", "Disabled"),
            ("manual", "Manual"),
            ("ai", "AI"),
        ],
        string="BookAI Mode",
        default="disabled",
        required=True,
        help="Disabled: BookAI does nothing for this site.\n"
        "Manual: BookAI only acts when triggered by a person.\n"
        "AI: BookAI can act automatically.",
    )
    wa_phone_id = fields.Many2one(
        "bookai.wa.phone",
        string="WA Phone Number",
        ondelete="set null",
        help="WhatsApp phone number used by this site.",
    )

    _sql_constraints = [
        ("code_unique", "unique(code)", "The code of a site must be unique."),
    ]

    @api.constrains("code")
    def _check_code(self):
        for rec in self:
            if rec.code and rec.code != rec.code.strip():
                raise ValidationError(
                    _("The code of a site cannot start or end with spaces.")
                )

    @api.depends("name", "code")
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = f"[{rec.code}] {rec.name}" if rec.code else rec.name
