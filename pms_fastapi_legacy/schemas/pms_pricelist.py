from .base import LegacyBaseModel, LegacyInt


class PmsPricelistSearch(LegacyBaseModel):
    pmsPropertyId: LegacyInt | None = None
    pmsPropertyIds: list[LegacyInt] = None
    saleChannelId: LegacyInt | None = None
    daily: bool | None = None


class PmsPricelistInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    name: str | None = None
    cancelationRuleId: LegacyInt | None = None
    defaultAvailabilityPlanId: LegacyInt | None = None
    pmsPropertyIds: list[LegacyInt | None] = None
    saleChannelIds: list[LegacyInt | None] = None
