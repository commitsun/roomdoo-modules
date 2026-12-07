# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo import models


class PmsProperty(models.Model):
    _inherit = "pms.property"

    def _get_api_ine_category(self):
        if not self.ine_category_id:
            return super()._get_api_ine_category()
        return self.ine_category_id.category + " (" + self.ine_category_id.type + ")"

    def _can_download_api_ine_report(self):
        return bool(self.ine_tourism_number and self.ine_category_id)
