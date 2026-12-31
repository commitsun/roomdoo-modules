from .base import LegacyBaseModel, LegacyInt


class ResPartnerCategoryInfo(LegacyBaseModel):
    id: LegacyInt | None = None
    name: str | None = None
    parentId: LegacyInt | None = None
