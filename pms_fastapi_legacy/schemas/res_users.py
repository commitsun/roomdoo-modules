from .base import LegacyBaseModel, LegacyInt


class PmsResUsersInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    name: str | None = None
    userFirstName: str | None = None
    userImageBase64: str | None = None
    userRole: str | None = None
