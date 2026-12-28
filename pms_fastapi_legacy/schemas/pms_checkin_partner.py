from .base import LegacyBaseModel, LegacyInt


class PmsCheckinPartnerInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    partnerId: LegacyInt | None = None
    reservationId: LegacyInt | None = None
    name: str | None = None
    firstname: str | None = None
    lastname: str | None = None
    lastname2: str | None = None
    email: str | None = None
    mobile: str | None = None
    documentLegalRepresentative: str | None = None
    relationship: str | None = None
    responsibleCheckinPartnerId: LegacyInt | None = None
    # The minors travel on their own with the authorization of their legal
    # guardian, so no relationship with an accompanying guest is required. It
    # is a single declaration for the whole booking: it is exchanged on every
    # guest, and all the guests of the booking report the same value. Omitting
    # it leaves it as it was, sending false withdraws it.
    unaccompaniedMinors: bool | None = None
    documentType: LegacyInt | None = None
    documentNumber: str | None = None
    documentExpeditionDate: str | None = None
    documentSupportNumber: str | None = None
    documentCountryId: LegacyInt | None = None
    gender: str | None = None
    birthdate: str | None = None
    residenceStreet: str | None = None
    zip: str | None = None
    residenceCity: str | None = None
    nationality: LegacyInt | None = None
    countryState: LegacyInt | None = None
    countryStateName: str | None = None
    countryId: LegacyInt | None = None
    checkinPartnerState: str | None = None
    actionOnBoard: bool | None = None
    originInputData: str | None = None
    signature: str | None = None
    isAlreadyInReservation: bool | None = None


class PmsCheckinPartnerInfoOutput(PmsCheckinPartnerInfo):
    """The guest as it is reported, with the data that is never written back.

    A single datamodel is used as the request and the response of the guest
    endpoints, and base_rest builds the same schema for both, so read only data
    would show up as writable. It lives here instead.
    """

    # Read only. Every guest of the booking whose birthdate is known is under
    # the age of majority, which is when the declaration above is meaningful.
    allGuestsMinors: bool | None = None
    # Read only. Name of the stored guardian authorization, null when there is
    # none. The document itself is exchanged through its own endpoints.
    minorsAuthorizationFilename: str | None = None
