from .base import LegacyBaseModel, LegacyInt


class PmsAmenitySearchParam(LegacyBaseModel):
    name: str | None = None
    pmsPropertyId: LegacyInt


class PmsAmenityInfo(LegacyBaseModel):
    id: LegacyInt
    name: str
    defaultCode: str | None = None
    amenityTypeId: LegacyInt | None = None
    addInRoomName: bool | None = None
