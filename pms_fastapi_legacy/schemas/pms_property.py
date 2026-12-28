from .base import LegacyBaseModel, LegacyFloat, LegacyInt


class PmsPropertySearchParam(LegacyBaseModel):
    name: str = None


class RoomdooAppMenu(LegacyBaseModel):
    label: str
    id: LegacyInt | None = None


class PmsPropertyCurrency(LegacyBaseModel):
    id: LegacyInt | None = None
    name: str | None = None
    code: str | None = None


class PmsPropertyInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    name: str | None = None
    stateName: str | None = None
    company: str | None = None
    defaultPricelistId: LegacyInt | None = None
    colorOptionConfig: str | None = None
    preReservationColor: str | None = None
    confirmedReservationColor: str | None = None
    paidReservationColor: str | None = None
    onBoardReservationColor: str | None = None
    paidCheckinReservationColor: str | None = None
    outReservationColor: str | None = None
    staffReservationColor: str | None = None
    toAssignReservationColor: str | None = None
    overPaymentColor: str | None = None
    pendingPaymentReservationColor: str | None = None
    simpleOutColor: str | None = None
    simpleInColor: str | None = None
    simpleFutureColor: str | None = None
    warningToInvoiceColor: str | None = None
    language: str
    hotelImageUrl: str | None = None
    street: str | None = None
    street2: str | None = None
    zip: str | None = None
    city: str | None = None
    ineCategory: str | None = None
    cardexWarning: str | None = None
    companyPrivacyPolicy: str | None = None
    isOCRAvailable: bool
    canDownloadIneReport: bool
    companyName: str | None = None
    maxAmountSimplifiedInvoice: LegacyFloat | None = None
    supportUrl: RoomdooAppMenu = None
    linksRoomdoo: list[RoomdooAppMenu] = None
    warningToInvoiceColor: str | None = None
    currency: PmsPropertyCurrency = None
