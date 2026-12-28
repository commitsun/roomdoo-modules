from .base import LegacyBaseModel, LegacyInt


class ResCityZipSearchParam(LegacyBaseModel):
    address: str = None


class ResCityZipInfo(LegacyBaseModel):
    resZipId: LegacyInt | None = None
    cityId: str | None = None
    stateId: LegacyInt | None = None
    stateName: str | None = None
    countryId: LegacyInt | None = None
    zipCode: str | None = None
