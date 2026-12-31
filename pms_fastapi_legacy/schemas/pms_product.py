from .base import LegacyBaseModel, LegacyInt


class PmsProductSearchParam(LegacyBaseModel):
    name: str | None = None
    pmsPropertyId: LegacyInt


class PmProductInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    name: str | None = None
    perDay: bool | None = None
    perPerson: bool | None = None
    consumedOn: str | None = None
