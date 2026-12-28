from .base import LegacyBaseModel, LegacyFloat, LegacyInt
from .pms_rest_metadata import PmsRestMetadata


class PmsTransactionSearchParam(PmsRestMetadata):
    pmsPropertyId: LegacyInt
    filter: str | None = None
    dateStart: str | None = None
    dateEnd: str | None = None
    transactionMethodId: LegacyInt | None = None
    transactionType: str | None = None


class PmsTransactionInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    name: str | None = None
    date: str | None = None
    journalId: LegacyInt | None = None
    amount: LegacyFloat | None = None
    partnerId: LegacyInt | None = None
    reservationIds: list[LegacyInt] = None
    folioId: LegacyInt | None = None
    destinationJournalId: LegacyInt | None = None
    reference: str | None = None
    paymentReference: str | None = None
    pmsPropertyId: LegacyInt | None = None
    createUid: LegacyInt | None = None
    transactionType: str | None = None
    isReconcilied: bool | None = None
    downPaymentInvoiceId: LegacyInt | None = None
    # REVIEW: Fields to avoid?:
    partnerName: str | None = None


class PmsTransactionsResults(LegacyBaseModel):
    transactions: list[PmsTransactionInfo] = None
    total: LegacyFloat | None = None
    totalTransactions: LegacyInt | None = None
