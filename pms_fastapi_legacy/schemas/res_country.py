from .base import LegacyBaseModel, LegacyInt


class PmsResCountriesInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    name: str | None = None
    code: str | None = None


class PmsResCountryStatesInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    name: str | None = None
