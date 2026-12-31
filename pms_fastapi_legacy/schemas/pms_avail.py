from .base import LegacyBaseModel, LegacyInt


class PmsAvailSearchParam(LegacyBaseModel):
    availabilityFrom: str | None
    availabilityTo: str | None
    pmsPropertyId: LegacyInt | None
    pricelistId: LegacyInt | None = None
    roomTypeId: LegacyInt | None = None
    realAvail: bool | None = None
    currentLines: list[LegacyInt] = None


class PmsAvailInfo(LegacyBaseModel):
    date: str
    roomIds: list[LegacyInt] | None = None


class PmsAvailInfoRoomType(LegacyBaseModel):
    roomTypeId: LegacyInt
    count: LegacyInt
