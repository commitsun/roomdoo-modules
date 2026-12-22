from datetime import datetime

import pytz

from odoo import fields, models

from odoo.addons.pms_fastapi.dependencies import PublicEnv
from odoo.addons.pms_fastapi.utils import ApiProblem
from odoo.addons.pms_fastapi_customer_portal.routers.portal import HELPER
from odoo.addons.pms_fastapi_customer_portal.schemas.portal_folio import (
    COMPLETED_GUEST_STATES,
)

from ..models.fastapi_endpoint import access_code_router
from ..schemas.portal_access_code import (
    LIVE_CODE_STATES,
    PortalAccessCode,
    PortalAccessCodes,
    PortalAccessCodeStatus,
    PortalRevealedAccessCode,
    PortalRevealedAccessCodes,
)

# Reservations whose guests get no door code any more.
CLOSED_RESERVATION_STATES = ("cancel", "done")


@access_code_router.get("/portal/{token}/access-codes")
async def list_portal_access_codes(env: PublicEnv, token: str) -> PortalAccessCodes:
    """Door codes of the rooms with a completed check-in, without their PIN."""
    try:
        return env[HELPER].new().get_access_codes(token)
    except ApiProblem as problem:
        return problem.response


@access_code_router.post("/portal/{token}/access-codes/reveal")
async def reveal_portal_access_codes(
    env: PublicEnv, token: str
) -> PortalRevealedAccessCodes:
    """PIN of the active door codes. Every PIN returned is logged."""
    try:
        return env[HELPER].new().reveal_access_codes(token)
    except ApiProblem as problem:
        return problem.response


class CustomerPortalAccessCodeRouterHelper(models.AbstractModel):
    _inherit = HELPER

    def get_access_codes(self, token) -> PortalAccessCodes:
        folio = self._get_folio(token)
        return PortalAccessCodes(
            items=[item for item, _code in self._get_access_codes(folio)]
        )

    def reveal_access_codes(self, token) -> PortalRevealedAccessCodes:
        """The PIN of each active code of the folio, as the guest asks for it.

        Each PIN returned is logged as an access of the portal user, so a PIN
        only leaves Odoo when the guest asks for it, and on record."""
        folio = self._get_folio(token)
        codes = self.env["lock.code"].sudo()
        for item, code in self._get_access_codes(folio):
            if item.status == PortalAccessCodeStatus.active and code.pin:
                codes |= code
        self._log_pin_access(codes)
        return PortalRevealedAccessCodes(
            items=[PortalRevealedAccessCode.from_lock_code(code) for code in codes]
        )

    def _get_access_codes(self, folio):
        """The door codes of the folio rooms, each with its lock code.

        A reservation has them once one of its guests completed the check-in,
        until it is cancelled or done. A room whose code is not created yet
        comes with no lock code, when the room has a smart lock.
        """
        access_codes = []
        for reservation in folio.reservation_ids.sorted("id"):
            if reservation.state in CLOSED_RESERVATION_STATES:
                continue
            guests = reservation.checkin_partner_ids.filtered(
                lambda guest: guest.state in COMPLETED_GUEST_STATES
            )
            if not guests:
                continue
            codes = self._get_portal_lock_codes(reservation)
            if codes:
                access_codes += [
                    (PortalAccessCode.from_lock_code(code, guests), code)
                    for code in codes
                ]
            elif reservation.preferred_room_id.lock_vendor_id:
                item = PortalAccessCode.from_pms_reservation(
                    reservation, guests, self._get_arrival_datetime(reservation)
                )
                access_codes.append((item, codes))
        return access_codes

    def _get_portal_lock_codes(self, reservation):
        """The lock codes of the reservation the guests are told about.

        Every live code, one per room after a room change; otherwise the most
        recent code, which tells why the room has no usable one.
        """
        codes = reservation.lock_code_ids
        live = codes.filtered(lambda code: code.state in LIVE_CODE_STATES)
        if live:
            return live.sorted(lambda code: (code.date_from, code.id))
        return codes.sorted("id")[-1:]

    def _get_arrival_datetime(self, reservation):
        """The arrival of the reservation, naive in UTC as Odoo stores it.

        ``checkin_datetime`` reads the arrival hour in the timezone of the
        current user, and the portal user has none: the hour is read here in
        the timezone of the property. A reservation with no arrival hour
        arrives at the default arrival hour of the property.
        """
        if not reservation.checkin:
            return None
        pms_property = reservation.pms_property_id
        arrival_hour = reservation.arrival_hour or pms_property.default_arrival_hour
        arrival = datetime.combine(
            reservation.checkin,
            pms_property.hour_str_to_time(arrival_hour),
        )
        return (
            pytz.timezone(pms_property.tz or "UTC")
            .localize(arrival)
            .astimezone(pytz.utc)
            .replace(tzinfo=None)
        )

    def _log_pin_access(self, codes):
        """Log an access of the portal user to the PIN of each code.

        The access log is read-only for every user, hence the sudo."""
        now = fields.Datetime.now()
        self.env["lock.code.access.log"].sudo().create(
            [
                {
                    "lock_code_id": code.id,
                    "user_id": self.env.user.id,
                    "accessed_at": now,
                }
                for code in codes
            ]
        )
