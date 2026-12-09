from datetime import datetime, timezone
from enum import Enum

from pydantic import Field

from odoo.addons.pms_fastapi.schemas.base import PmsBaseModel


class PortalAccessCodeStatus(str, Enum):
    scheduled = "scheduled"
    active = "active"
    unavailable = "unavailable"


# Lock code states that still lead to a usable code: waiting for the vendor
# or for the start of their validity, or open.
LIVE_CODE_STATES = ("pending", "syncing", "scheduled", "active")
CODE_STATUSES = {
    "pending": PortalAccessCodeStatus.scheduled,
    "syncing": PortalAccessCodeStatus.scheduled,
    "scheduled": PortalAccessCodeStatus.scheduled,
    "active": PortalAccessCodeStatus.active,
    "expired": PortalAccessCodeStatus.unavailable,
    "failed": PortalAccessCodeStatus.unavailable,
    "cancelled": PortalAccessCodeStatus.unavailable,
}


def _utc(value):
    """An Odoo datetime, naive in UTC, as an aware one: sent with ``Z``."""
    return value.replace(tzinfo=timezone.utc) if value else None


class PortalAccessCode(PmsBaseModel):
    """The door code of a room of the folio, never with its PIN."""

    reservationId: int
    roomId: int
    roomName: str
    roomTypeName: str
    guestNames: list[str] = Field(default_factory=list)
    status: PortalAccessCodeStatus
    activatesAt: datetime | None
    validUntil: datetime | None

    @classmethod
    def _from_room(cls, reservation, room, guests, status, activates_at, valid_until):
        return cls(
            reservationId=reservation.id,
            roomId=room.id,
            roomName=room.name or "",
            roomTypeName=room.room_type_id.name or "",
            guestNames=[name for name in guests.mapped("name") if name],
            status=status,
            activatesAt=_utc(activates_at),
            validUntil=_utc(valid_until),
        )

    @classmethod
    def from_lock_code(cls, code, guests):
        status = CODE_STATUSES[code.state]
        scheduled = status == PortalAccessCodeStatus.scheduled
        return cls._from_room(
            code.reservation_id,
            code.room_id,
            guests,
            status,
            code.date_from if scheduled else None,
            code.date_to,
        )

    @classmethod
    def from_pms_reservation(cls, reservation, guests, arrival):
        """The room of a reservation whose code is not created yet: it is
        scheduled until the arrival."""
        return cls._from_room(
            reservation,
            reservation.preferred_room_id,
            guests,
            PortalAccessCodeStatus.scheduled,
            arrival,
            None,
        )


class PortalAccessCodes(PmsBaseModel):
    items: list[PortalAccessCode] = Field(default_factory=list)


class PortalRevealedAccessCode(PmsBaseModel):
    """The PIN of an active code and the key that confirms it on the keypad."""

    reservationId: int
    roomId: int
    pin: str
    confirmKey: str

    @classmethod
    def from_lock_code(cls, code):
        return cls(
            reservationId=code.reservation_id.id,
            roomId=code.room_id.id,
            pin=code.pin,
            confirmKey=code.vendor_id.pin_confirm_key or "",
        )


class PortalRevealedAccessCodes(PmsBaseModel):
    items: list[PortalRevealedAccessCode] = Field(default_factory=list)
