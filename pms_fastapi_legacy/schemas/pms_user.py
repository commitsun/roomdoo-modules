from .base import LegacyBaseModel, LegacyInt


class PmsApiRestUserInput(LegacyBaseModel):
    username: str | None = None
    password: str | None = None
    newPassword: str | None = None
    userId: LegacyInt | None = None
    userEmail: str | None = None
    resetToken: str | None = None
    url: str | None = None


class PmsApiRestUserOutput(LegacyBaseModel):
    token: str | None = None
    expirationDate: LegacyInt | None = None
    userId: LegacyInt
    userName: str
    userFirstName: str | None = None
    userEmail: str | None = None
    userPhone: str | None = None
    userImageBase64: str | None = None
    userImageUrl: str | None = None
    defaultPropertyId: LegacyInt | None = None
    defaultPropertyName: str | None = None
    availabilityRuleFields: list[str] | None = None
    userRole: str | None = None


class PmsApiRestUserLoginOutput(LegacyBaseModel):
    login: str
