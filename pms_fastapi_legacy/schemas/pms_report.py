from .base import LegacyBaseModel, LegacyInt


class PmsReportSearchParam(LegacyBaseModel):
    dateFrom: str | None = None
    dateTo: str | None = None
    pmsPropertyId: LegacyInt | None = None


class PmsTransactionReportOutput(LegacyBaseModel):
    fileName: str | None = None
    binary: str | None = None
