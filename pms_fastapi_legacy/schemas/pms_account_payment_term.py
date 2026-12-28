from .base import LegacyBaseModel, LegacyInt


class PmsAccountTransactiontTermInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    name: str | None = None
