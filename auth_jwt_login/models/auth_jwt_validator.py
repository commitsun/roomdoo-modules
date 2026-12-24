from odoo import fields, models

from odoo.addons.auth_jwt.exceptions import UnauthorizedInvalidToken


class AuthJwtValidator(models.Model):
    _inherit = "auth.jwt.validator"

    user_id_strategy = fields.Selection(
        selection_add=[("login", "Login")],
        ondelete={"login": "cascade"},
    )

    def _get_uid(self, payload):
        if self.user_id_strategy == "login":
            if "username" in payload:
                user = self.env["res.users"].search(
                    [("login", "=", payload["username"])]
                )
                if not user:
                    raise UnauthorizedInvalidToken()
                return user.id
            else:
                raise UnauthorizedInvalidToken()
        else:
            return super()._get_uid(payload)
