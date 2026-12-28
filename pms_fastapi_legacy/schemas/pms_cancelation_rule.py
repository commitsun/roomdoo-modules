from .base import LegacyBaseModel, LegacyInt


class PmsCancelationRuleSearchParam(LegacyBaseModel):
    pricelistId: LegacyInt | None = None
    pmsPropertyId: str | None = None


class PmsCancelationRuleInfo(LegacyBaseModel):
    id: LegacyInt
    name: str
