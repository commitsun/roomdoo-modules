from odoo import api, models


class ResPartnerIdNumber(models.Model):
    _inherit = "res.partner.id_number"

    def _get_api_support_number(self):
        return self.support_number

    @api.model
    def _get_api_support_number_vals(self, support_number):
        return {"support_number": support_number}
