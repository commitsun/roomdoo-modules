from .base import LegacyBaseModel, LegacyFloat, LegacyInt


class PmsDashboardSearchParam(LegacyBaseModel):
    date: str | None = None
    pmsPropertyId: LegacyInt | None = None


class PmsDashboardRangeDatesSearchParam(LegacyBaseModel):
    dateFrom: str | None = None
    dateTo: str | None = None
    pmsPropertyId: LegacyInt | None = None


class PmsDashboardPendingReservations(LegacyBaseModel):
    date: str | None = None
    pendingArrivalReservations: LegacyInt | None = None
    completedArrivalReservations: LegacyInt | None = None
    pendingDepartureReservations: LegacyInt | None = None
    completedDepartureReservations: LegacyInt | None = None


class PmsDashboardStateRooms(LegacyBaseModel):
    date: str | None = None
    numOccupiedRooms: LegacyInt | None = None
    numFreeRooms: LegacyInt | None = None
    numOutOfServiceRooms: LegacyInt | None = None


class PmsDashboardReservationsBySaleChannel(LegacyBaseModel):
    saleChannelName: str | None = None
    percentageReservationsSoldBySaleChannel: LegacyInt | None = None


class PmsDashboardNumericResponse(LegacyBaseModel):
    value: LegacyFloat | None = None


class PmsDashboardDailyBilling(LegacyBaseModel):
    date: str | None = None
    billing: LegacyFloat | None = None
