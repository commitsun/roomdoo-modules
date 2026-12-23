from odoo import models
from odoo.tools.sql import table_exists

# Where the back office sends a user who owes the required access steps.
REQUIRED_STEPS_URL = "/web/login/pms_required_steps"
# Ids of the challenges of required steps that a write must leave alone: the
# one whose step is writing the new credential.
KEEP_STEPS_CONTEXT = "pms_keep_steps_ids"


class ResUsers(models.Model):
    _inherit = "res.users"

    def write(self, vals):
        res = super().write(vals)
        # A device remembered at login skips the code. With a new password it
        # must not: a cookie stolen together with the old password would
        # otherwise walk past the second factor.
        if "password" in vals:
            self._pms_fastapi_forget_devices()
        # A login half way through proved credentials that may no longer be
        # the account's, so it starts over: otherwise whoever held the old
        # password could still choose the new one, or get a session without
        # the second factor that was just turned on.
        if (
            "password" in vals
            or "totp_secret" in vals
            or ("active" in vals and not vals["active"])
        ):
            self._pms_fastapi_drop_challenges()
        return res

    def _pms_fastapi_forget_devices(self):
        # Imported here: the routers import the models package while loading.
        from odoo.addons.pms_fastapi.routers.login import DEVICE_SCOPE

        self.env["auth_totp.device"].sudo().search(
            [("user_id", "in", self.ids), ("scope", "=", DEVICE_SCOPE)]
        ).unlink()

    def _pms_fastapi_drop_challenges(self):
        """Close the logins of these users still waiting for a code or steps."""
        self.env["pms.fastapi.mfa.challenge"].sudo().search(
            [("user_id", "in", self.ids)]
        ).unlink()
        # The table is new: code may run before the module update creates it.
        if not table_exists(self.env.cr, "pms_fastapi_access_challenge"):
            return
        keep = self.env.context.get(KEEP_STEPS_CONTEXT) or []
        self.env["pms.fastapi.access.challenge"].sudo().search(
            [("user_id", "in", self.ids), ("id", "not in", keep)]
        ).unlink()

    def _mfa_url(self):
        # The back office asks for none of the required steps, so a user who
        # owes them keeps a half open session there, without access, and is
        # told to take them in the app.
        if self._pms_api_pending_access_steps():
            return REQUIRED_STEPS_URL
        return super()._mfa_url()

    def _compute_session_token(self, sid):
        # Nor does a session of the back office outlive the marking, however
        # it was opened: with no token to match, it ends at its next request.
        # The cache stays on the token itself, the steps are asked every time.
        token = super()._compute_session_token(sid)
        if token and self.sudo()._pms_api_pending_access_steps():
            return False
        return token
