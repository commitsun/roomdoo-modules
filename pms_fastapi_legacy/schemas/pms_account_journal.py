from .base import LegacyBaseModel, LegacyInt


class PmsAccountJournalSearchParam(LegacyBaseModel):
    pmsPropertyId: LegacyInt = None
    roomIds: list[LegacyInt] | None = None


class PmsAccountJournalInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    name: str | None = None
    type: str | None = None
    allowedPayments: bool | None = None
