from .base import LegacyBaseModel, LegacyInt


class PmsIdCategoryInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    documentType: str | None = None
    code: str | None = None
    countryIds: list[LegacyInt] | None = None
