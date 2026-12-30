from odoo import api, models


class ResPartner(models.Model):
    _inherit = "res.partner"

    @api.model
    def _get_partner_from_token(self, token):
        partner = super()._get_partner_from_token(token)
        # Some modules take a valid sign-up link as a password: the Roomdoo
        # team never has one, whatever is sent to them, while host is their
        # way in (an adopted portal user gets its own back when it ends).
        if partner:
            users = partner.sudo().with_context(active_test=False).user_ids
            if users.filtered(lambda u: u._host_sso_in_access()):
                return None
        return partner
