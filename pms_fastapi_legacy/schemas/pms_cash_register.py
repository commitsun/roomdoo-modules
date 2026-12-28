from .base import LegacyBaseModel, LegacyFloat, LegacyInt


class PmsCashRegisterInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    state: str | None = None
    userId: LegacyInt | None = None
    balance: LegacyFloat | None = None
    dateTime: str | None = None


class PmsCashRegisterSearchParam(LegacyBaseModel):
    journalId: LegacyInt | None = None


class PmsCashRegisterAction(LegacyBaseModel):
    action: str | None = None
    pmsPropertyId: LegacyInt | None = None
    amount: LegacyFloat | None = None
    journalId: LegacyInt | None = None
    forceAction: bool | None = None


class PmsCashRegisterResult(LegacyBaseModel):
    result: bool = None
    diff: LegacyFloat | None = None
