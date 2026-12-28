# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo import models

from ..router import l10n_es_router


class FastapiEndpoint(models.Model):
    _inherit = "fastapi.endpoint"

    def _get_pms_legacy_api_routers(self):
        return super()._get_pms_legacy_api_routers() + [l10n_es_router]
