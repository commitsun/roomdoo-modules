from .base import LegacyBaseModel, LegacyFloat, LegacyInt


class PmsInvoiceLineInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    name: str | None = None
    quantity: LegacyFloat | None = None
    priceUnit: LegacyFloat | None = None
    total: LegacyFloat | None = None
    discount: LegacyFloat | None = None
    displayType: str | None = None
    saleLineId: LegacyInt | None = None
    isDownPayment: bool | None = None
