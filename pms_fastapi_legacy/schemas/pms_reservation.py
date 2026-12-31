from .base import LegacyBaseModel, LegacyFloat, LegacyInt
from .pms_checkin_partner import PmsCheckinPartnerInfo
from .pms_reservation_line import PmsReservationLineInfo
from .pms_rest_metadata import PmsRestMetadata
from .pms_service import PmsServiceInfo


class PmsReservationSearchParam(PmsRestMetadata):
    pmsPropertyId: LegacyInt | None
    toAssign: bool | None = None
    createDateFrom: str | None = None
    createDateTo: str | None = None
    ids: list[LegacyInt] = None
    lastUpdateFrom: str | None = None
    cancelDateFrom: str | None = None
    cancelDateTo: str | None = None


class PmsReservationShortInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    boardServiceId: LegacyInt | None = None
    checkin: str | None = None
    checkout: str | None = None
    roomTypeId: LegacyInt | None = None
    roomTypeClassId: LegacyInt | None = None
    preferredRoomId: LegacyInt | None = None
    name: str | None = None
    adults: LegacyInt | None = None
    stateCode: str | None = None
    stateDescription: str | None = None
    children: LegacyInt | None = None
    paymentState: str | None = None
    readyForCheckin: bool | None = None
    allowedCheckout: bool | None = None
    isSplitted: bool | None = None
    priceTotal: LegacyFloat | None = None
    servicesCount: LegacyInt | None = None
    folioSequence: LegacyInt | None = None
    pricelistId: LegacyInt | None = None
    nights: LegacyInt | None = None
    numServices: LegacyInt | None = None
    toAssign: bool | None = None
    overbooking: bool | None = None
    isBlocked: bool | None = None
    reservationType: str | None = None
    segmentationId: LegacyInt | None = None
    isOverNightRoom: bool | None = None
    lastUpdateFrom: str | None = None
    createDate: str | None = None
    partnerId: LegacyInt | None = None


class PmsReservationInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    name: str | None = None
    folioId: LegacyInt | None = None
    folioSequence: LegacyInt | None = None
    partnerName: str | None = None
    boardServiceId: LegacyInt | None = None
    boardServices: list[PmsServiceInfo] | None = None
    saleChannelId: LegacyInt | None = None
    agencyId: LegacyInt | None = None
    userId: LegacyInt | None = None

    checkin: str | None = None
    checkout: str | None = None
    arrivalHour: str | None = None
    departureHour: str | None = None
    roomTypeId: LegacyInt | None = None
    preferredRoomId: LegacyInt | None = None
    pricelistId: LegacyInt | None = None

    adults: LegacyInt | None = None
    overbooking: bool | None = None
    externalReference: str | None = None
    stateCode: str | None = None
    stateDescription: str | None = None
    cancelledReason: str | None = None
    cancelDate: str | None = None
    children: LegacyInt | None = None
    readyForCheckin: bool | None = None
    checkinPartnerCount: LegacyInt | None = None
    allowedCheckout: bool | None = None
    isSplitted: bool | None = None
    pendingCheckinData: LegacyInt | None = None
    createDate: str | None = None
    segmentationId: LegacyInt | None = None
    cancelationRuleId: LegacyInt | None = None
    toAssign: bool | None = None
    toCheckout: bool | None = None
    undoOnboard: bool | None = None
    reservationType: str | None = None

    priceTotal: LegacyFloat | None = None
    priceTax: LegacyFloat | None = None
    discount: LegacyFloat | None = None
    servicesDiscount: LegacyFloat | None = None
    commissionAmount: LegacyFloat | None = None
    commissionPercent: LegacyFloat | None = None
    priceOnlyServices: LegacyFloat | None = None
    priceOnlyRoom: LegacyFloat | None = None
    nights: LegacyInt | None = None
    numServices: LegacyInt | None = None

    reservationLines: list[PmsReservationLineInfo] | None = None
    services: list[PmsServiceInfo] | None = None
    partnerRequests: str | None = None
    isReselling: bool | None = None
    createdBy: str | None = None
    isBlocked: bool | None = None

    partnerId: LegacyInt | None = None
    partnerEmail: str | None = None
    partnerPhone: str | None = None

    # TODO: Refact
    # messages = fields.List(fields.Dict(required=False, allow_none=True))


class PmsReservationPublicInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    roomTypeName: str | None = None
    reservationReference: str | None = None
    checkinNamesCompleted: list[str | None] = None
    accessToken: str | None = None
    # Per-reservation counterpart of pms.folio.public.info.shareUrl.
    shareUrl: str | None = None
    nights: LegacyInt | None = None
    checkin: str | None = None
    checkout: str | None = None
    adults: LegacyInt | None = None
    children: LegacyInt | None = None
    reservationAmount: LegacyFloat | None = None
    folio_sequence: LegacyInt | None = None
    checkinPartners: list[PmsCheckinPartnerInfo] = None
