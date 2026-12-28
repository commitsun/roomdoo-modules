from .base import LegacyBaseModel


class PmsResLangInfo(LegacyBaseModel):
    code: str | None = None
    name: str | None = None
