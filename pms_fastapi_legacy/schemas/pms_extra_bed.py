from .base import LegacyBaseModel, LegacyInt


class PmsExtraBedSearchParam(LegacyBaseModel):
    name: str | None = None
    pmsPropertyId: LegacyInt
    dateFrom: str | None = None
    dateTo: str | None = None


class PmsExtraBedInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    name: str | None = None
    dailyLimitConfig: LegacyInt | None = None
    dailyLimitAvail: LegacyInt | None = None
