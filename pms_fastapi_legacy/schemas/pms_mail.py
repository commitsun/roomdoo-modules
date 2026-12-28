from .base import LegacyBaseModel, LegacyInt


class PmsMailInfo(LegacyBaseModel):
    mailType: str | None = None
    subject: str | None = None
    bodyMail: str | None = None
    partnerIds: list[LegacyInt] = None
    emailAddresses: list[str] = None
