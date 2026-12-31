from .base import LegacyBaseModel, LegacyFloat, LegacyInt
from .pms_rest_metadata import PmsRestMetadata


class PmsPartnerSearchParam(PmsRestMetadata):
    id: LegacyInt | None = None
    documentType: LegacyInt | None = None
    documentNumber: str | None = None
    name: str | None = None
    housedNow: bool | None = None
    housedLastWeek: bool | None = None
    housedLastMonth: bool | None = None
    filter: str | None = None
    filterByType: str | None = None


class PmsPartnerInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    name: str | None = None
    firstname: str | None = None
    lastname: str | None = None
    lastname2: str | None = None
    email: str | None = None
    mobile: str | None = None
    phone: str | None = None
    documentType: LegacyInt | None = None
    documentNumber: str | None = None
    documentExpeditionDate: str | None = None
    documentSupportNumber: str | None = None
    documentCountryId: LegacyInt | None = None
    gender: str | None = None
    birthdate: str | None = None
    age: LegacyInt | None = None
    residenceStreet: str | None = None
    residenceStreet2: str | None = None
    residenceCity: str | None = None
    residenceZip: str | None = None
    nationality: LegacyInt | None = None
    residenceStateId: LegacyInt | None = None
    isAgency: bool | None = None
    isCompany: bool | None = None
    street: str | None = None
    street2: str | None = None
    zip: str | None = None
    city: str | None = None
    stateId: LegacyInt | None = None
    countryId: LegacyInt | None = None
    residenceCountryId: LegacyInt | None = None
    vatNumber: str | None = None
    vatDocumentType: str | None = None
    comment: str | None = None
    language: str | None = None
    userId: LegacyInt | None = None
    paymentTerms: LegacyInt | None = None
    pricelistId: LegacyInt | None = None
    salesReference: str | None = None
    saleChannelId: LegacyInt | None = None
    commission: LegacyFloat | None = None
    invoicingPolicy: str | None = None
    daysAutoInvoice: LegacyInt | None = None
    invoicingMonthDay: LegacyInt | None = None
    invoiceToAgency: str | None = None
    tagIds: list[LegacyInt | None] = None
    lastStay: str | None = None


class PmsPartnerResults(LegacyBaseModel):
    partners: list[PmsPartnerInfo] = None
    total: LegacyInt | None = None
