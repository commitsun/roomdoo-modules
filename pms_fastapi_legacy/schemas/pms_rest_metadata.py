from .base import LegacyBaseModel, LegacyInt


class PmsRestMetadata(LegacyBaseModel):
    orderBy: str | None = None
    limit: LegacyInt | None = None
    offset: LegacyInt | None = None
    orderDesc: bool | None = None
