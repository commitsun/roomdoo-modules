from .base import LegacyBaseModel, LegacyFloat, LegacyInt


class PmsServiceLineInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    date: str | None = None
    priceUnit: LegacyFloat | None = None
    discount: LegacyFloat | None = None
    quantity: LegacyInt | None = None
    isBoardService: bool | None = None
