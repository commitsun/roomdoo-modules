from .base import LegacyBaseModel, LegacyFloat, LegacyInt, OptionalIdQueryInt


class PmsPriceSearchParam(LegacyBaseModel):
    dateFrom: str | None
    dateTo: str | None
    pmsPropertyId: LegacyInt | None
    # Optional: without it the property default pricelist is used
    pricelistId: OptionalIdQueryInt | None = None
    roomTypeId: LegacyInt | None = None
    boardServiceId: LegacyInt | None = None
    boardServiceLineId: LegacyInt | None = None
    productId: LegacyInt | None = None
    productQty: LegacyInt | None = None
    partnerId: LegacyInt | None = None
    isAdults: bool | None = None
    isChildren: bool | None = None
    # Optional, room types only: without them the price is the one for the
    # default occupancy of the room type
    adults: LegacyInt | None = None
    children: LegacyInt | None = None


class PmsPriceInfo(LegacyBaseModel):
    date: str
    price: LegacyFloat
