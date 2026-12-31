from .base import LegacyBaseModel, LegacyInt


class PmsSaleChannelSearchParam(LegacyBaseModel):
    pmsPropertyIds: list[LegacyInt] = None
    isOnLine: bool | None = None


class PmsSaleChannelInfo(LegacyBaseModel):
    id: LegacyInt
    name: str
    channelType: str | None
    iconUrl: str | None = None
    isOnLine: bool
