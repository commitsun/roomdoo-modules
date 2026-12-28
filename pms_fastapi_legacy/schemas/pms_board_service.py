from .base import LegacyBaseModel, LegacyFloat, LegacyInt


class PmsBoardServiceSearchParam(LegacyBaseModel):
    name: str | None = None
    pmsPropertyId: LegacyInt | None = None
    roomTypeId: LegacyInt | None = None


class PmsBoardServiceInfo(LegacyBaseModel):
    id: LegacyInt
    name: str
    roomTypeId: LegacyInt
    amount: LegacyFloat = None
    boardServiceId: LegacyInt = None
    productIds: list[LegacyInt] = None
    boardServiceLineIds: list[LegacyInt] = None
    isDefaultBoardService: bool = None
    pricelistIds: list[LegacyInt] = None
