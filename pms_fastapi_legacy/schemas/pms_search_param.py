from .base import LegacyBaseModel, LegacyInt


class PmsSearchParam(LegacyBaseModel):
    pmsPropertyId: LegacyInt | None = None
    pmsPropertyIds: list[LegacyInt] = None
    ids: list[LegacyInt] = None
