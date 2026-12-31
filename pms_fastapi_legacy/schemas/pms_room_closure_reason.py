from .base import LegacyBaseModel, LegacyInt


class PmsRoomClosureReasonInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    name: str | None = None
    description: str | None = None
