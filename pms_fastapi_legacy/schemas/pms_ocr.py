from .base import LegacyBaseModel, LegacyInt


class PmsOcrInput(LegacyBaseModel):
    imageBase64Front: str
    imageBase64Back: str = None
    pmsPropertyId: LegacyInt


class PmsOcrCheckinResult(LegacyBaseModel):
    nationality: LegacyInt | None = None
    countryId: LegacyInt | None = None
    firstname: str | None = None
    lastname: str | None = None
    lastname2: str | None = None
    gender: str | None = None
    birthdate: str | None = None
    documentType: LegacyInt | None = None
    documentExpeditionDate: str | None = None
    documentSupportNumber: str | None = None
    documentNumber: str | None = None
    residenceStreet: str | None = None
    residenceCity: str | None = None
    countryState: LegacyInt | None = None
    documentCountryId: LegacyInt | None = None
    zip: str | None = None
