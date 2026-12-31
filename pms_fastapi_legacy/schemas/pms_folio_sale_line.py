from .base import LegacyBaseModel, LegacyFloat, LegacyInt


class PmsFolioSaleInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    name: str | None = None
    priceUnit: LegacyFloat | None = None
    qtyToInvoice: LegacyFloat | None = None
    qtyInvoiced: LegacyFloat | None = None
    priceTotal: LegacyFloat | None = None
    discount: LegacyFloat | None = None
    productQty: LegacyFloat | None = None
    reservationId: LegacyInt | None = None
    serviceId: LegacyInt | None = None
    displayType: str | None = None
    defaultInvoiceTo: LegacyInt | None = None
    isDownPayment: bool | None = None
    sectionId: LegacyInt | None = None
