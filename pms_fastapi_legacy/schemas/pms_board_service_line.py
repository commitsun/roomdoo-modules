from .base import LegacyBaseModel, LegacyFloat, LegacyInt


class PmsBoardServiceLineSearchParam(LegacyBaseModel):
    boardServiceId: LegacyInt


class PmsBoardServiceLineInfo(LegacyBaseModel):
    id: LegacyInt
    name: str
    boardServiceId: LegacyInt
    productId: LegacyInt
    amount: LegacyFloat = None
    isAdults: bool = None
    isChildren: bool = None
