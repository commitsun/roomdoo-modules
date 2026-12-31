from .base import LegacyBaseModel


class PmsWizardStateInfo(LegacyBaseModel):
    code: str
    title: str | None = None
    text: str | None = None
