from odoo import fields, models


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

    # The REST API contract carries some data that only a country's guest
    # registration uses (document support number, relationship with the
    # responsible adult, unaccompanied minors). Without a localization they are
    # reported empty and ignored on write; localization modules such as
    # pms_api_rest_l10n_es override these hooks.

    def _get_api_support_number(self):
        """Return the support number of the guest's identity document."""
        return False

    def _set_api_support_number(self, support_number):
        """Store the support number of the guest's identity document."""
        return

    def _get_api_minors_values(self):
        """Return the relationship and unaccompanied minors data of the guest,
        as the REST API reports it."""
        self.ensure_one()
        return {
            "relationship": "",
            "responsibleCheckinPartnerId": None,
            "unaccompaniedMinors": False,
            "allGuestsMinors": False,
            "minorsAuthorizationFilename": None,
        }
