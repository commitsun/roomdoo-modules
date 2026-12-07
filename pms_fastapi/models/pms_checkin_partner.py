from odoo import api, fields, models

# Context key the staff check-in API sets on the guests it writes: the property
# of the folio, so that the document lookup only finds contacts it may use.
CHECKIN_PROPERTY_SCOPE = "pms_fastapi_checkin_property_id"


class PmsCheckinPartner(models.Model):
    _inherit = "pms.checkin.partner"

    origin_input_data = fields.Selection(
        [
            ("wizard", "Wizard"),
            ("wizard-precheckin", "Wizard-Precheckin"),
            ("form", "Form"),
            ("regular_customer", "Regular Customer"),
            ("ocr", "OCR"),
            ("ocr-precheckin", "OCR-Precheckin"),
            ("precheckin", "Precheckin"),
        ],
    )
    responsible_checkin_partner_id = fields.Many2one(
        comodel_name="pms.checkin.partner",
        string="Responsible adult",
        help="Guest of the same folio who is responsible for this one.",
        ondelete="set null",
    )

    @api.model
    def _get_partner_by_document(self, document_number, document_type):
        """Link a guest written through the check-in API only to a contact the
        hotel of its folio may use.

        The lookup of the core searches every contact of the database, so a
        hotel user could link a guest of its own folio to a contact of another
        company or of a user account, and then read and change its data through
        the guest. A contact of a user account, of another company or restricted
        to other properties is left out, and the guest gets a contact of its own.
        """
        partners = super()._get_partner_by_document(document_number, document_type)
        property_id = self.env.context.get(CHECKIN_PROPERTY_SCOPE)
        if not property_id or not partners:
            return partners
        pms_property = self.env["pms.property"].sudo().browse(property_id)
        return partners.filtered(
            lambda partner: self._checkin_linkable_partner(partner, pms_property)
        )

    @api.model
    def _checkin_linkable_partner(self, partner, pms_property):
        """Whether the hotel of ``pms_property`` may link a guest to ``partner``."""
        # The contact of any account (staff, API or portal user, even archived)
        # is never linked: the guest's data would rewrite its email and identity.
        if partner.with_context(active_test=False).user_ids:
            return False
        if partner.company_id and partner.company_id != pms_property.company_id:
            return False
        return not partner.pms_property_ids or pms_property in partner.pms_property_ids
