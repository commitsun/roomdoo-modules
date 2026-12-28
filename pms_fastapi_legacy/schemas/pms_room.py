from .base import LegacyBaseModel, LegacyInt


class PmsRoomSearchParam(LegacyBaseModel):
    name: str = None
    pmsPropertyId: LegacyInt
    availabilityFrom: str = None
    availabilityTo: str = None
    currentLines: list[LegacyInt] = None
    pricelistId: LegacyInt = None


class PmsRoomInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    name: str | None = None
    roomTypeId: LegacyInt | None = None
    capacity: LegacyInt | None = None
    childrenCapacity: LegacyInt | None = None
    shortName: str | None = None
    roomTypeClassId: LegacyInt | None = None
    ubicationId: LegacyInt | None = None
    extraBedsAllowed: LegacyInt | None = None
    roomAmenityIds: list[LegacyInt] | None = None
    roomAmenityInName: str | None = None
    pmsPropertyId: LegacyInt | None = None
    cleaningStatus: str | None = None
