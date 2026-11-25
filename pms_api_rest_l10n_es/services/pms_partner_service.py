# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo.addons.component.core import Component


class PmsPartnerService(Component):
    _inherit = "pms.partner.service"

    def _get_partner_fiscal_document_vals(self, pms_partner_info):
        vals = super()._get_partner_fiscal_document_vals(pms_partner_info)
        if vals:
            return vals
        # Any document other than a tax identification number (a passport, a
        # foreign identity card...) is the AEAT identification of the contact.
        return {
            "aeat_identification_type": pms_partner_info.vatDocumentType,
            "aeat_identification": pms_partner_info.vatNumber,
        }
