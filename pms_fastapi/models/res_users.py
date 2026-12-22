from odoo import models

# Where the back office sends a user who owes the required access steps.
REQUIRED_STEPS_URL = "/web/login/pms_required_steps"


class ResUsers(models.Model):
    _inherit = "res.users"

    def write(self, vals):
        res = super().write(vals)
        # A device remembered at login skips the code. With a new password it
        # must not: a cookie stolen together with the old password would
        # otherwise walk past the second factor.
        if "password" in vals:
            self._pms_fastapi_forget_devices()
        return res

    def _pms_fastapi_forget_devices(self):
        # Imported here: the routers import the models package while loading.
        from odoo.addons.pms_fastapi.routers.login import DEVICE_SCOPE

        self.env["auth_totp.device"].sudo().search(
            [("user_id", "in", self.ids), ("scope", "=", DEVICE_SCOPE)]
        ).unlink()

    def _mfa_url(self):
        # The back office asks for none of the required steps, so a user who
        # owes them keeps a half open session there, without access, and is
        # told to take them in the app.
        if self._pms_api_pending_access_steps():
            return REQUIRED_STEPS_URL
        return super()._mfa_url()
