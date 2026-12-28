from .base import LegacyBaseModel, LegacyFloat, LegacyInt
from .pms_service_line import PmsServiceLineInfo


class PmsServiceInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    reservationId: LegacyInt | None = None
    name: str | None = None
    productId: LegacyInt | None = None
    quantity: LegacyInt | None = None
    priceTotal: LegacyFloat | None = None
    priceSubtotal: LegacyFloat | None = None
    priceTaxes: LegacyFloat | None = None
    discount: LegacyFloat | None = None
    isBoardService: bool | None = None
    serviceLines: list[PmsServiceLineInfo] = None
    priceUnit: LegacyFloat | None = None
    isCancelPenalty: bool | None = None
    boardServiceLineId: LegacyInt | None = None
