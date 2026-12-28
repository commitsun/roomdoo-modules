from .base import LegacyBaseModel, LegacyInt


class PmsAvailabilityPlanRuleSearchParam(LegacyBaseModel):
    dateFrom: str = None
    dateTo: str = None
    pmsPropertyId: LegacyInt


class PmsAvailabilityPlanRuleInfo(LegacyBaseModel):
    availabilityRuleId: LegacyInt | None = None
    minStay: LegacyInt | None = None
    minStayArrival: LegacyInt | None = None
    maxStay: LegacyInt | None = None
    maxStayArrival: LegacyInt | None = None
    closed: bool | None = None
    closedDeparture: bool | None = None
    closedArrival: bool | None = None
    roomTypeId: LegacyInt | None = None
    date: str | None = None
    quota: LegacyInt | None = None
    maxAvailability: LegacyInt | None = None
    pmsPropertyId: LegacyInt | None = None
    availabilityPlanId: LegacyInt | None = None


class PmsAvailabilityPlanRulesInfo(LegacyBaseModel):
    availabilityPlanRules: list[PmsAvailabilityPlanRuleInfo] = None
