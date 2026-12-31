from .base import LegacyBaseModel, LegacyInt


class PmsAgencySearchParam(LegacyBaseModel):
    name: str | None = None
    otas: bool | None = None


class PmsAgencyInfo(LegacyBaseModel):
    id: LegacyInt
    name: str
    imageUrl: str | None = None
    saleChannelId: LegacyInt | None = None
    excludePaymentReminders: bool | None = None
