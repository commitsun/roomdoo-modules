from .base import LegacyBaseModel, LegacyFloat, LegacyInt
from .pms_folio_sale_line import PmsFolioSaleInfo
from .pms_invoice_line import PmsInvoiceLineInfo
from .pms_rest_metadata import PmsRestMetadata


class PmsInvoiceSearchParam(PmsRestMetadata):
    id: LegacyInt | None = None
    filter: str | None = None
    originAgencyId: LegacyInt | None = None
    paymentState: str | None = None
    dateStart: str | None = None
    dateEnd: str | None = None
    pmsPropertyId: LegacyInt | None = None


class PmsAccountInvoiceInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    amount: LegacyFloat | None = None
    name: str | None = None
    date: str | None = None
    paymentState: str | None = None
    state: str | None = None
    # REVIEW: partnerName??, is not enought partnerId?
    partnerName: str | None = None
    partnerId: LegacyInt | None = None
    moveLines: list[PmsInvoiceLineInfo] | None = None
    folioId: LegacyInt | None = None
    saleLines: list[PmsFolioSaleInfo] = None
    narration: str | None = None
    portalUrl: str | None = None
    moveType: str | None = None
    isReversed: bool | None = None
    isDownPaymentInvoice: bool | None = None
    isSimplifiedInvoice: bool | None = None
    reversedEntryId: LegacyInt | None = None
    # REVIEW: originDownPaymentId Only input field to service to
    # create downpayment invoices from payments
    originDownPaymentId: LegacyInt | None = None
    originAgencyId: LegacyInt | None = None
    ref: str | None = None
    pmsPropertyId: LegacyInt | None = None


class PmsInvoiceResults(LegacyBaseModel):
    invoices: list[PmsAccountInvoiceInfo] = None
    total: LegacyFloat | None = None
    totalInvoices: LegacyInt | None = None


class PmsAccountSendSearchParam(LegacyBaseModel):
    invoiceIds: list[LegacyInt] | None = None
    partnerIds: list[LegacyInt] | None = None
    emailAddresses: list[str] | None = None
    isEmail: bool | None = None
    isPrint: bool | None = None
