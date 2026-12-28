from .base import LegacyBaseModel, LegacyFloat, LegacyInt
from .pms_reservation import PmsReservationInfo, PmsReservationPublicInfo
from .pms_rest_metadata import PmsRestMetadata
from .pms_service import PmsServiceInfo
from .pms_transaction import PmsTransactionInfo


class PmsFolioSearchParam(PmsRestMetadata):
    pmsPropertyId: LegacyInt | None
    dateFrom: str | None = None
    dateTo: str | None = None
    filter: str | None = None
    filterByState: str | None = None
    last: bool | None = None
    ids: list[LegacyInt] = None
    createDateFrom: str | None = None
    createDateTo: str | None = None
    lastUpdateFrom: str | None = None
    checkinDate: str | None = None
    checkoutDate: str | None = None
    pendingCheckin: bool | None = None
    pendingCheckout: bool | None = None
    completedCheckin: bool | None = None
    completedCheckout: bool | None = None


class PmsFolioInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    name: str | None = None
    partnerName: str | None = None
    partnerPhone: str | None = None
    partnerEmail: str | None = None
    state: str | None = None
    amountTotal: LegacyFloat | None = None
    reservationType: str | None = None
    pendingAmount: LegacyFloat | None = None
    firstCheckin: str | None = None
    lastCheckout: str | None = None
    createDate: str | None = None
    createdBy: str | None = None

    pmsPropertyId: LegacyInt | None = None
    partnerId: LegacyInt | None = None
    reservations: list[PmsReservationInfo] | None = None

    services: list[PmsServiceInfo] | None = None
    pricelistId: LegacyInt | None = None
    saleChannelId: LegacyInt | None = None
    agencyId: LegacyInt | None = None
    externalReference: str | None = None
    closureReasonId: LegacyInt | None = None
    outOfServiceDescription: str | None = None
    preconfirm: bool | None = None
    internalComment: str | None = None
    # REVIEW: Mail workflow folio
    sendConfirmationMail: bool | None = None
    cancelReservations: bool | None = None
    confirmReservations: bool | None = None
    invoiceStatus: str | None = None
    portalUrl: str | None = None
    accessToken: str | None = None
    language: str | None = None
    transactions: list[PmsTransactionInfo] | None = None


class PmsFolioShortInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    name: str | None = None
    state: str | None = None
    partnerName: str | None = None
    partnerPhone: str | None = None
    partnerEmail: str | None = None
    amountTotal: LegacyFloat | None = None
    pendingAmount: LegacyFloat | None = None
    paymentStateCode: str | None = None
    paymentStateDescription: str | None = None
    reservations: list[dict | None] = None
    numReservations: LegacyInt | None = None
    reservationType: str | None = None
    closureReasonId: LegacyInt | None = None
    agencyId: LegacyInt | None = None
    pricelistId: LegacyInt | None = None
    saleChannelId: LegacyInt | None = None
    firstCheckin: str | None = None
    lastCheckout: str | None = None
    createDate: str | None = None
    createHour: str | None = None


class PmsFolioPublicInfo(LegacyBaseModel):
    pmsCompanyName: str | None = None
    pmsPropertyName: str | None = None
    pmsPropertyStreet: str | None = None
    pmsPropertyCity: str | None = None
    pmsPropertyState: str | None = None
    pmsPropertyZip: str | None = None
    pmsPropertyPhoneNumber: str | None = None
    pmsPropertyLogo: str | None = None
    pmsPropertyImage: str | None = None
    pmsPropertyIneCategory: str | None = None
    pmsPropertyPrivacyPolicy: str | None = None
    pmsPropertyIsOCRAvailable: bool | None = None
    pmsPropertyId: LegacyInt | None = None
    folioPartnerName: str | None = None
    folioRoomTypesDescription: str | None = None
    folioReference: str | None = None
    folioPaymentLink: str | None = None
    folioPortalLink: str | None = None
    # URL to hand to a guest instead of the plain SPA one: it previews with the
    # hotel name and picture in WhatsApp and the like, then forwards here.
    # Empty when roomdoo_precheckin_share is not installed.
    shareUrl: str | None = None
    folioPendingAmount: LegacyFloat | None = None
    folioNumCheckins: LegacyInt | None = None
    folioCheckinNamesCompleted: list[str | None] = None
    reservations: list[PmsReservationPublicInfo]
    cardexWarning: str | None = None


class PmsFolioPaymentLinkInfo(LegacyBaseModel):
    paymentLink: str


class PmsFolioPaymentLinkSearchParam(LegacyBaseModel):
    amount: LegacyFloat | None = None
