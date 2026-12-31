from .base import LegacyBaseModel, LegacyInt


class PmsRoomTypeClassSearchParam(LegacyBaseModel):
    name: str | None = None
    pmsPropertyIds: list[LegacyInt] = None


class PmsRoomTypeClassInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    name: str | None = None
    defaultCode: str | None = None
    pmsPropertyIds: list[LegacyInt] = None
    imageUrl: str | None = None
