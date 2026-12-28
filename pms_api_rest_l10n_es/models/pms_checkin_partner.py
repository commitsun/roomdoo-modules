# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo import models

from odoo.addons.pms_fastapi_legacy.services.pms_reservation_service import (
    find_opposite_relationship,
)


class PmsCheckinPartner(models.Model):
    _inherit = "pms.checkin.partner"

    def _get_api_support_number(self):
        return self.support_number

    def _set_api_support_number(self, support_number):
        self.support_number = support_number

    def _get_api_minors_values(self):
        values = super()._get_api_minors_values()
        folio = self.folio_id
        values.update(
            {
                # ses_partners_relationship is stored from the guest's own
                # perspective (e.g. "HJ"), but the API contract exchanges the
                # responsible adult's perspective (e.g. "PM"), so it is
                # inverted back here
                "relationship": find_opposite_relationship(
                    self.ses_partners_relationship
                )
                if self.ses_partners_relationship
                else "",
                "responsibleCheckinPartnerId": self.ses_related_checkin_partner_id.id
                or None,
                # The unaccompanied minors declaration and its authorization
                # belong to the folio, not to the guest: the guardians may be
                # booked in one reservation and the minors in another one of
                # the same folio. Every guest reports the same value.
                "unaccompaniedMinors": folio.ses_unaccompanied_minors,
                "allGuestsMinors": folio.ses_all_guests_minors,
                "minorsAuthorizationFilename": (
                    folio.ses_minors_authorization_filename or None
                ),
            }
        )
        return values
