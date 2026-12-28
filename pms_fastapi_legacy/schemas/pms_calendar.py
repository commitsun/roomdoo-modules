from .base import LegacyBaseModel, LegacyFloat, LegacyInt


class PmsReservationUpdates(LegacyBaseModel):
    reservationLinesChanges: list[dict | None] = None
    preferredRoomId: LegacyInt | None = None
    boardServiceId: LegacyInt | None = None
    pricelistId: LegacyInt | None = None
    adults: LegacyInt | None = None
    children: LegacyInt | None = None
    segmentationId: LegacyInt | None = None


class PmsCalendarSwapInfo(LegacyBaseModel):
    pmsPropertyId: LegacyInt
    roomId: LegacyInt
    date: str
    reservationLineIds: list[LegacyInt] = None


class PmsCalendarSearchParam(LegacyBaseModel):
    dateFrom: str | None = None
    dateTo: str | None = None
    pmsPropertyId: LegacyInt
    pricelistId: LegacyInt | None = None
    availabilityPlanId: LegacyInt | None = None


class PmsCalendarHeaderSearchParam(LegacyBaseModel):
    dateFrom: str | None = None
    dateTo: str | None = None
    pmsPropertyId: LegacyInt
    roomIds: list[LegacyInt] = None


class PmsCalendarFreeDailyRoomsByType(LegacyBaseModel):
    date: str
    roomTypeId: LegacyInt
    freeRooms: LegacyInt


class PmsCalendarDailyInvoicing(LegacyBaseModel):
    date: str
    invoicingTotal: LegacyFloat


class PmsCalendarHeaderInfo(LegacyBaseModel):
    date: str
    dailyBilling: LegacyFloat
    freeRooms: LegacyInt
    occupancyRate: LegacyFloat
    overbooking: bool | None = None


class PmsCalendarInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    state: str | None = None
    date: str | None = None
    roomId: LegacyInt | None = None
    roomTypeName: str | None = None
    toAssign: bool | None = None
    splitted: bool | None = None
    partnerId: LegacyInt | None = None
    partnerName: str | None = None
    folioId: LegacyInt | None = None
    reservationId: LegacyInt | None = None
    reservationName: str | None = None
    reservationType: str | None = None
    isFirstNight: bool | None = None
    isLastNight: bool | None = None
    totalPrice: LegacyFloat | None = None
    pendingPayment: LegacyFloat | None = None
    numNotifications: LegacyInt | None = None
    adults: LegacyInt | None = None
    children: LegacyInt | None = None
    nextLineSplitted: bool | None = None
    previousLineSplitted: bool | None = None
    closureReasonId: LegacyInt | None = None
    priceDayTotal: LegacyFloat | None = None
    priceDayTotalServices: LegacyFloat | None = None
    isReselling: bool = None
    isWarningToInvoice: bool = None
    precheckinStatus: str | None = None


class PmsCalendarRenderInfo(LegacyBaseModel):
    roomId: LegacyInt
    capacity: LegacyInt
    roomTypeClassId: LegacyInt
    roomTypeId: LegacyInt
    dates: list[dict] = None


class PmsCalendarPricesRulesRenderInfo(LegacyBaseModel):
    roomTypeId: LegacyInt
    dates: list[dict] = None


class PmsCalendarAlertsPerDay(LegacyBaseModel):
    date: str
    overbooking: bool
