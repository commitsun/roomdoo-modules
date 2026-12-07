# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo import api, models


class ResPartnerIdNumber(models.Model):
    _inherit = "res.partner.id_number"

    def _get_api_support_number(self):
        """Return the support number of the identity document, which only some
        countries use. Localization modules such as pms_api_rest_l10n_es
        override this hook. Works on an empty recordset."""
        return False

    @api.model
    def _get_api_support_number_vals(self, support_number):
        """Return the values that store the support number sent through the
        API for an identity document. Ignored here, see
        ``_get_api_support_number``."""
        return {}
