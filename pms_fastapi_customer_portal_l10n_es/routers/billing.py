from odoo import models

from odoo.addons.l10n_es_aeat_partner_identification.models.res_partner import (
    AEAT_TYPES_ID_CATEGORY_MAP,
)
from odoo.addons.pms_fastapi_customer_portal.routers.billing import BILLING_HELPER

PASSPORT_AEAT_TYPE = "03"
# The AEAT identification type of each fiscal document type that has one.
AEAT_TYPE_BY_DOCUMENT_TYPE = {
    document_type: aeat_type
    for aeat_type, document_type in AEAT_TYPES_ID_CATEGORY_MAP.items()
}


class CustomerPortalBillingRouterHelper(models.AbstractModel):
    """The Spanish fiscal documents in the portal billing data."""

    _inherit = BILLING_HELPER

    # Person of the booking

    def _has_fiscal_number(self, partner):
        """The AEAT number of a contact (a passport, residential certificate
        or another document) is its fiscal number when it has no VAT."""
        return super()._has_fiscal_number(partner) or bool(
            partner.aeat_identification_type and partner.aeat_identification
        )

    # Company or person to add

    def _get_fiscal_document_errors(self, document_type, number, country):
        """A Spaniard cannot be invoiced with a passport, as the staff invoice
        check rules. The portal does not ask where the passport was issued,
        so a passport with an address in Spain counts as Spanish."""
        errors = super()._get_fiscal_document_errors(document_type, number, country)
        if document_type == AEAT_TYPES_ID_CATEGORY_MAP[
            PASSPORT_AEAT_TYPE
        ] and country == self.env.ref("base.es"):
            errors.append(self._field_error("fiscalDocumentType", "spanishPassport"))
        return errors

    def _find_contact_by_document(self, document_type, number, country):
        """The contact with an AEAT document, found as the staff contacts
        find its duplicates (``get_duplicate_aeat``)."""
        aeat_type = AEAT_TYPE_BY_DOCUMENT_TYPE.get(document_type)
        if not aeat_type:
            return super()._find_contact_by_document(document_type, number, country)
        partners = self.env["res.partner"].sudo()
        return (partners.get_duplicate_aeat(aeat_type, number) or partners)[:1]
