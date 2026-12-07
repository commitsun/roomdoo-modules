# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import base64

from odoo import _
from odoo.exceptions import MissingError, ValidationError
from odoo.http import content_disposition, request

from odoo.addons.base_rest import restapi
from odoo.addons.component.core import Component
from odoo.addons.pms_api_rest.pms_api_rest_utils import pms_api_check_access

# Cap for the guardian authorization upload. Generous for a scanned document,
# small enough that a mistaken upload does not fill the filestore.
MAX_MINORS_AUTHORIZATION_SIZE = 10 * 1024 * 1024


class PmsReservationService(Component):
    _inherit = "pms.reservation.service"

    def mapping_checkin_partner_values(
        self, pms_checkin_partner_info, partner_id=False
    ):
        vals = super().mapping_checkin_partner_values(
            pms_checkin_partner_info, partner_id=partner_id
        )
        vals["support_number"] = pms_checkin_partner_info.documentSupportNumber
        return vals

    def _write_unaccompanied_minors(self, checkin_partner, unaccompanied_minors):
        """Store the unaccompanied minors declaration, which lives on the folio.

        ``None`` means the field was not sent, and the declaration is left as it
        was. This is not the usual mapping behaviour, where an absent field is
        written as empty, and it cannot be: the declaration is folio wide, so
        that would silently withdraw a declaration made through another guest on
        every request that writes any other guest of the folio.
        """
        if unaccompanied_minors is None:
            return
        checkin_partner.folio_id.ses_unaccompanied_minors = unaccompanied_minors

    def _write_responsible_relationship(self, pms_checkin_partner_info):
        if not pms_checkin_partner_info.responsibleCheckinPartnerId:
            return
        responsible_checkin_partner_record = (
            self.env["pms.checkin.partner"]
            .sudo()
            .search([("id", "=", pms_checkin_partner_info.responsibleCheckinPartnerId)])
        )
        if responsible_checkin_partner_record and pms_checkin_partner_info.relationship:
            responsible_checkin_partner_record.ses_partners_relationship = (
                pms_checkin_partner_info.relationship
            )

    def _get_reservation_checkin_partner(self, reservation_id, checkin_partner_id):
        checkin_partner = (
            self.env["pms.checkin.partner"]
            .sudo()
            .search(
                [
                    ("id", "=", checkin_partner_id),
                    ("reservation_id", "=", reservation_id),
                ]
            )
        )
        if not checkin_partner:
            raise MissingError(_("Checkin partner not found"))
        pms_api_check_access(user=self.env.user, records=checkin_partner)
        return checkin_partner

    def _store_minors_authorization(self, checkin_partner, content, filename):
        if not content:
            raise ValidationError(_("The uploaded authorization is empty"))
        if len(content) > MAX_MINORS_AUTHORIZATION_SIZE:
            raise ValidationError(
                _("The uploaded authorization is larger than %s MB")
                % (MAX_MINORS_AUTHORIZATION_SIZE // (1024 * 1024))
            )
        checkin_partner.folio_id.write(
            {
                "ses_minors_authorization": base64.b64encode(content),
                "ses_minors_authorization_filename": filename,
            }
        )

    def _read_minors_authorization(self, checkin_partner):
        folio = checkin_partner.folio_id
        if not folio.ses_minors_authorization:
            raise MissingError(_("There is no authorization stored"))
        return (
            base64.b64decode(folio.ses_minors_authorization),
            folio.ses_minors_authorization_filename or "authorization",
        )

    # The upload has a path of its own, unlike the download and the removal
    # below, because a cors preflight only advertises the methods of the single
    # route it matches, and every http method is a route of its own here. On a
    # shared path the browser would be told that only DELETE is allowed and
    # would block the upload. GET needs no such permission, being safelisted.
    @restapi.method(
        [
            (
                [
                    "/p/<int:reservation_id>/checkin-partners/"
                    "<int:checkin_partner_id>/minors-authorization",
                ],
                "PUT",
            )
        ],
        auth="jwt_api_pms",
    )
    def upload_minors_authorization(self, reservation_id, checkin_partner_id):
        """Store the guardian authorization of the unaccompanied minors.

        The document is uploaded as ``multipart/form-data`` under the ``file``
        part, so a scanned document does not pay the base64 overhead of the
        datamodel fields. It is read straight from the request because
        ``restapi.MultipartFormData`` cannot be used: the base_rest dispatcher
        leaves the uploaded files out of ``request.params``, so declaring the
        parts would never reach them.

        There is a single authorization per folio, whichever of its guests it is
        uploaded through.
        """
        checkin_partner = self._get_reservation_checkin_partner(
            reservation_id, checkin_partner_id
        )
        upload = request.httprequest.files.get("file")
        if not upload:
            raise ValidationError(
                _("The authorization must be uploaded in the 'file' part")
            )
        self._store_minors_authorization(
            checkin_partner, upload.read(), upload.filename
        )
        return checkin_partner.id

    @restapi.method(
        [
            (
                [
                    "/<int:reservation_id>/checkin-partners/"
                    "<int:checkin_partner_id>/minors-authorization",
                ],
                "GET",
            )
        ],
        auth="jwt_api_pms",
        output_param=restapi.BinaryData(),
    )
    def download_minors_authorization(self, reservation_id, checkin_partner_id):
        """Download the stored guardian authorization of the unaccompanied minors."""
        checkin_partner = self._get_reservation_checkin_partner(
            reservation_id, checkin_partner_id
        )
        content, filename = self._read_minors_authorization(checkin_partner)
        return request.make_response(
            content,
            headers=[
                # Served as an opaque download and never inline: the file comes
                # from whatever the establishment scanned, and letting the
                # browser render it would turn an HTML or SVG upload into a
                # script running on the API origin.
                ("Content-Type", "application/octet-stream"),
                ("X-Content-Type-Options", "nosniff"),
                ("Content-Disposition", content_disposition(filename)),
                ("Content-Length", len(content)),
            ],
        )

    @restapi.method(
        [
            (
                [
                    "/<int:reservation_id>/checkin-partners/"
                    "<int:checkin_partner_id>/minors-authorization",
                ],
                "DELETE",
            )
        ],
        auth="jwt_api_pms",
    )
    def delete_minors_authorization(self, reservation_id, checkin_partner_id):
        """Remove the stored guardian authorization of the unaccompanied minors."""
        checkin_partner = self._get_reservation_checkin_partner(
            reservation_id, checkin_partner_id
        )
        checkin_partner.folio_id.write(
            {
                "ses_minors_authorization": False,
                "ses_minors_authorization_filename": False,
            }
        )
        return checkin_partner.id
