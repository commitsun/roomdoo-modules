from .base import LegacyBaseModel, LegacyInt


class PmsAmenityTypeSearchParam(LegacyBaseModel):
    name: str | None = None
    pmsPropertyId: LegacyInt


class PmsAmenityTypeInfo(LegacyBaseModel):
    id: LegacyInt
    name: str
