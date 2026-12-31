from .base import LegacyBaseModel, LegacyFloat, LegacyInt


class PmsReservationLineSearchParam(LegacyBaseModel):
    date: str = None
    dateFrom: str = None
    dateTo: str = None
    reservationId: LegacyInt = None
    pmsPropertyId: LegacyInt = None
    roomId: LegacyInt = None
    overbooking: bool = None


class PmsReservationLineInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    date: str | None = None
    price: LegacyFloat | None = None
    discount: LegacyFloat | None = None
    cancelDiscount: LegacyFloat | None = None
    roomId: LegacyInt | None = None
    reservationId: LegacyInt | None = None
    pmsPropertyId: LegacyInt | None = None
    isReselling: bool | None = None
    reservationType: str | None = None
    state: str | None = None
    isSplitted: bool | None = None
