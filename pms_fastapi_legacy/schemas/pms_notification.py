from .base import LegacyBaseModel, LegacyInt


class PmsNotificationSearch(LegacyBaseModel):
    fromTimestamp: str = None
    pmsPropertyId: LegacyInt = None


class PmsNotificationInfo(LegacyBaseModel):
    pmsPropertyId: LegacyInt = None
    folioId: LegacyInt = None
    timeStamp: LegacyInt = None
    folioName: str = None
    partnerName: str = None
    saleChannelName: str | None = None
    numReservationsToAssign: LegacyInt = None
