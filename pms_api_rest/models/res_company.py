# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    pms_own_pricelists_only = fields.Boolean(
        string="Only own pricelists",
        help="The hotels of this company only list the pricelists assigned to "
        "them or to this company. Pricelists shared without a company, such as "
        "the general ones of other companies of the same instance, are not "
        "listed.",
    )
