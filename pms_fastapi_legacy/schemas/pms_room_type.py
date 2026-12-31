from .base import LegacyBaseModel, LegacyFloat, LegacyInt


class PmsRoomTypeSearchParam(LegacyBaseModel):
    name: str | None = None
    pmsPropertyIds: list[LegacyInt] = None


class PmsRoomTypeInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    name: str | None = None
    pmsPropertyIds: list[LegacyInt] = None
    defaultCode: str | None = None
    classId: LegacyInt | None = None
    price: LegacyFloat | None = None
    minPrice: LegacyFloat | None = None
    defaultMaxAvail: LegacyInt | None = None
    defaultQuota: LegacyInt | None = None
    # Room type the price is derived from, with its variation (type "amount"
    # or "percent", and value) and the pricelists it is derived in (empty for
    # all of them), on the days they have no rule for this one. All null when
    # the price is not derived
    priceBaseRoomTypeId: LegacyInt | None = None
    priceDerivationType: str | None = None
    priceDerivationValue: LegacyFloat | None = None
    priceDerivationPricelistIds: list[LegacyInt] | None = None
    maxOccupancy: LegacyInt | None = None
    defaultOccupancy: LegacyInt | None = None
