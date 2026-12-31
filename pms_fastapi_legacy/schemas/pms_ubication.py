from .base import LegacyBaseModel, LegacyInt


class PmsUbicationSearchParam(LegacyBaseModel):
    name: str | None = None
    pmsPropertyIds: list[LegacyInt] = None


class PmsUbicationInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    name: str | None = None
    pmsPropertyIds: list[LegacyInt] = None
