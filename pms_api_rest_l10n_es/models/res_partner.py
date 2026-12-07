# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo import api, models

# Spanish AEAT identity of the contact (l10n_es_aeat and its SII extensions),
# protected on the system "various" contact used for simplified invoices.
AEAT_PROTECTED_FIELDS = frozenset(
    {
        "aeat_identification",
        "aeat_identification_type",
        "aeat_anonymous_cash_customer",
        "aeat_simplified_invoice",
        "aeat_partner_name",
        "aeat_partner_vat",
        "aeat_partner_type",
    }
)


class ResPartner(models.Model):
    _inherit = "res.partner"

    @api.model
    def _get_various_partner_protected_fields(self):
        protected = super()._get_various_partner_protected_fields()
        return protected | {f for f in AEAT_PROTECTED_FIELDS if f in self._fields}

    @api.model
    def _get_api_vat_search_fields(self):
        return super()._get_api_vat_search_fields() + ["aeat_identification"]

    def _get_api_fiscal_document_values(self):
        values = super()._get_api_fiscal_document_values()
        if not self.vat:
            # Contacts without a Spanish tax number (foreigners, mostly) are
            # invoiced with the document they identify themselves with.
            values.update(
                {
                    "vatNumber": self.aeat_identification or None,
                    "vatDocumentType": self.aeat_identification_type or None,
                }
            )
        return values
