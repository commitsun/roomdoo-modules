# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from datetime import date

from pydantic import Field

from odoo.addons.pms_fastapi.schemas.base import PmsBaseModel


class CalendarNight(PmsBaseModel):
    """What the date picker shows of one night, for the party searched."""

    date: date
    available: bool = Field(
        description="The party can be lodged that night in the rooms searched, "
        "with an offer sold on the channel of the engine."
    )
    fromPrice: float | None = Field(
        description="Cheapest price of that one night for the party, taxes and "
        "tourist tax included, as the availability prices a one night stay. "
        "Null when not available."
    )
    minNights: int | None = Field(
        description="Minimum stay for an arrival that night, the lowest among the "
        "rates that sell it. Null when there is none."
    )
    closedToArrival: bool = Field(
        description="The night is sold but no stay can start on it: every rate "
        "that sells it closes the arrival."
    )


class CalendarResponse(PmsBaseModel):
    currency: str = Field(description="ISO 4217 currency code")
    nights: list[CalendarNight] = Field(description="One entry per night asked for.")
