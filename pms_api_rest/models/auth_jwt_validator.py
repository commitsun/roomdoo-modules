from odoo import models

from odoo.addons.auth_jwt.exceptions import UnauthorizedInvalidToken

PMS_API_VALIDATOR = "api_pms"


class AuthJwtValidator(models.Model):
    _inherit = "auth.jwt.validator"

    def _get_and_check_uid(self, payload):
        """Turn away, on every request, the users the PMS APIs are not for.

        Both the REST services and the FastAPI routes resolve their user here,
        so this is the one place that also stops the tokens and cookies that
        were handed out before the user lost its access, or before it was
        required some steps at its next login.
        """
        uid = super()._get_and_check_uid(payload)
        if self.name != PMS_API_VALIDATOR:
            return uid
        user = self.env["res.users"].sudo().browse(uid)
        if not user._pms_api_check_access() or user._pms_api_pending_access_steps():
            raise UnauthorizedInvalidToken()
        return uid
