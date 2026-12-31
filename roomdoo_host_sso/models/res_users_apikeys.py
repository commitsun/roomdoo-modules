from odoo import models


class ResUsersApikeys(models.Model):
    _inherit = "res.users.apikeys"

    def _check_credentials(self, *, scope, key):
        uid = super()._check_credentials(scope=scope, key=key)
        # The bearer routes check the key here, not through the credentials of
        # the user: while host is their only way in, a key opens nothing.
        if uid and self.env["res.users"].sudo().browse(uid)._host_sso_in_access():
            return None
        return uid
