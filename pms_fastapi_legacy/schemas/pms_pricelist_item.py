from .base import LegacyBaseModel, LegacyFloat, LegacyInt


class PmsPricelistItemSearchParam(LegacyBaseModel):
    dateFrom: str
    dateTo: str
    pmsPropertyId: LegacyInt


class PmsPricelistItemInfo(LegacyBaseModel):
    pricelistItemId: LegacyInt | None = None
    price: LegacyFloat | None = None
    roomTypeId: LegacyInt | None = None
    date: str | None = None
    pricelistId: LegacyInt | None = None
    pmsPropertyId: LegacyInt | None = None


class PmsPricelistItemsInfo(LegacyBaseModel):
    pricelistItems: list[PmsPricelistItemInfo] = None
