# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import base64

from fastapi import Request, Response
from starlette.datastructures import UploadFile

from odoo import _, api, models
from odoo.exceptions import MissingError, ValidationError
from odoo.http import content_disposition

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv
from odoo.addons.pms_fastapi_legacy.pms_api_rest_utils import pms_api_check_access
from odoo.addons.pms_fastapi_legacy.router import legacy_route

from ..router import l10n_es_router

# Cap for the guardian authorization upload. Generous for a scanned document,
# small enough that a mistaken upload does not fill the filestore.
MAX_MINORS_AUTHORIZATION_SIZE = 10 * 1024 * 1024

SERVICE = "pms.reservation.service"


# The upload has a path of its own, under /p/, unlike the download and the
# removal: the routing this API had answered a cors preflight with the methods
# of a single route, so on a shared path the browser would have been told that
# only DELETE was allowed. Its clients call it there.
@legacy_route(
    "PUT",
    [
        "/reservations/p/{reservation_id:int}/checkin-partners/"
        "{checkin_partner_id:int}/minors-authorization"
    ],
    router=l10n_es_router,
)
async def upload_minors_authorization(
    env: AuthenticatedEnv,
    request: Request,
    reservation_id: int,
    checkin_partner_id: int,
):
    async with request.form() as form:
        upload = form.get("file")
        file = (
            (await upload.read(), upload.filename)
            if isinstance(upload, UploadFile)
            else None
        )
    return env[SERVICE].upload_minors_authorization(
        reservation_id, checkin_partner_id, file
    )


@legacy_route(
    "GET",
    [
        "/reservations/{reservation_id:int}/checkin-partners/"
        "{checkin_partner_id:int}/minors-authorization"
    ],
    router=l10n_es_router,
)
async def download_minors_authorization(
    env: AuthenticatedEnv, reservation_id: int, checkin_partner_id: int
):
    return env[SERVICE].download_minors_authorization(
        reservation_id, checkin_partner_id
    )


@legacy_route(
    "DELETE",
    [
        "/reservations/{reservation_id:int}/checkin-partners/"
        "{checkin_partner_id:int}/minors-authorization"
    ],
    router=l10n_es_router,
)
async def delete_minors_authorization(
    env: AuthenticatedEnv, reservation_id: int, checkin_partner_id: int
):
    return env[SERVICE].delete_minors_authorization(reservation_id, checkin_partner_id)


class PmsReservationService(models.AbstractModel):
    _inherit = "pms.reservation.service"

    @api.private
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
                _(
                    "The uploaded authorization is larger than %s MB",
                    MAX_MINORS_AUTHORIZATION_SIZE // (1024 * 1024),
                )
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

    @api.private
    def upload_minors_authorization(self, reservation_id, checkin_partner_id, file):
        """Store the guardian authorization of the unaccompanied minors.

        The document is uploaded as ``multipart/form-data`` under the ``file``
        part, so a scanned document does not pay the base64 overhead of the
        schema fields. ``file`` is the content and the name of that part, or
        ``None`` when the request has no such file.

        There is a single authorization per folio, whichever of its guests it is
        uploaded through.
        """
        checkin_partner = self._get_reservation_checkin_partner(
            reservation_id, checkin_partner_id
        )
        if not file:
            raise ValidationError(
                _("The authorization must be uploaded in the 'file' part")
            )
        content, filename = file
        self._store_minors_authorization(checkin_partner, content, filename)
        return checkin_partner.id

    @api.private
    def download_minors_authorization(self, reservation_id, checkin_partner_id):
        """Download the stored guardian authorization of the unaccompanied minors."""
        checkin_partner = self._get_reservation_checkin_partner(
            reservation_id, checkin_partner_id
        )
        content, filename = self._read_minors_authorization(checkin_partner)
        return Response(
            content,
            # Served as an opaque download and never inline: the file comes
            # from whatever the establishment scanned, and letting the browser
            # render it would turn an HTML or SVG upload into a script running
            # on the API origin.
            media_type="application/octet-stream",
            headers={
                "X-Content-Type-Options": "nosniff",
                "Content-Disposition": content_disposition(filename),
            },
        )

    @api.private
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
