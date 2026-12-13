from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from odoo.addons.base.models.res_partner import _tz_get

WATCHED_FIELDS = {"name", "code", "bookai_mode", "tz", "email", "phone", "wa_phone_id"}


class BookaiSite(models.Model):
    """Generic scope of BookAI where there is no PMS.

    In a PMS instance, ``pms.property`` plays this role. Here a site is a
    plain record (for example the company itself) so that agents, documents,
    executions and usage keep a scope with the same field names the backend
    already reads. Like a hotel, a site is sent to the backend on every
    change (``property_updated``).
    """

    _name = "bookai.site"
    _inherit = ["bookai.webhook.mixin"]
    _description = "BooKAI Site"
    _order = "name, id"

    # Same webhook as pms.property in pms_bookai: the backend keeps one
    # Property per site, which runs and the WhatsApp number of the site need.
    _bookai_webhook_path = "/webhooks/property-updated"
    _bookai_webhook_event = "property_updated"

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

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._notify_bookai_webhook("upsert")
        return records

    def write(self, vals):
        result = super().write(vals)
        if WATCHED_FIELDS & set(vals):
            self._notify_bookai_webhook("upsert")
        return result

    def get_bookai_hotel_config_info(self):
        """The site as the backend reads a hotel (same keys as pms.property)."""
        self.ensure_one()
        phone = self.wa_phone_id.sudo()
        account = phone.wa_account_id
        return {
            "id": self.id,
            "name": self.name or "",
            "external_code": self.code or "",
            "bookai_mode": self.bookai_mode or "disabled",
            "tz": self.tz or "UTC",
            "email": self.email or "",
            "phone": self.phone or "",
            "bookai_wa_phone_number_id": phone.phone_number_id or None,
            "bookai_wa_display_number": phone.display_number or None,
            "bookai_wa_account_id": account.waba_id or None,
            "bookai_wa_access_token": account.access_token or None,
            "bookai_wa_verify_token": account.verify_token or None,
        }

    def _bookai_webhook_payload(self):
        return [
            {"property_id": rec.id, "property_data": rec.get_bookai_hotel_config_info()}
            for rec in self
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
