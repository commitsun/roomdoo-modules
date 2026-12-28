from .base import LegacyBaseModel, LegacyInt


class PmsReservationMessageInfo(LegacyBaseModel):
    reservationId: LegacyInt | None = None
    author: str | None = None
    message: str | None = None
    subject: str | None = None
    date: str | None = None
    messageType: str | None = None
    authorImageBase64: str | None = None
    authorImageUrl: str | None = None


class PmsFolioMessageInfo(LegacyBaseModel):
    author: str | None = None
    message: str | None = None
    subject: str | None = None
    date: str | None = None
    messageType: str | None = None
    authorImageBase64: str | None = None
    authorImageUrl: str | None = None


class PmsMessageInfo(LegacyBaseModel):
    folioMessages: list[PmsReservationMessageInfo] | None = None
    reservationMessages: list[PmsReservationMessageInfo] | None = None
