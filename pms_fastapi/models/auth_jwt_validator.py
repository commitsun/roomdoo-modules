from odoo import fields, models

from odoo.addons.auth_jwt.exceptions import UnauthorizedInvalidToken

PMS_API_VALIDATOR = "api_pms"


class AuthJwtValidator(models.Model):
    _inherit = "auth.jwt.validator"

    renew_cookie_on_response = fields.Boolean(
        default=True,
        help="Renew the cookie in every response to keep the client "
        "authenticated as long as it uses the API. Don't mark unless you have a "
        "way to invalidate sessions. When unmarked, the cookie is the token the "
        "login handed out, signed with the key of this validator, and it expires "
        "after its max age. Only the PMS API reads it.",
    )

    def _get_and_check_uid(self, payload):
        """Turn away, on every request, the users the PMS APIs are not for.

        The PMS API resolves its user here, so this is the one place that also
        stops the tokens and cookies that were handed out before the user lost
        its access.
        """
        uid = super()._get_and_check_uid(payload)
        if self.name != PMS_API_VALIDATOR:
            return uid
        if not self.env["res.users"].sudo().browse(uid)._pms_api_check_access():
            raise UnauthorizedInvalidToken()
        return uid
