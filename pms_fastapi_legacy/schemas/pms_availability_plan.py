from .base import LegacyBaseModel, LegacyInt


class PmsAvailabilityPlanInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    name: str | None = None
    pmsPropertyIds: list[LegacyInt | None] = None
