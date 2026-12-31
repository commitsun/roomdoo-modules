from typing import Annotated

from fastapi import Depends

from odoo import api, fields, models

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv

from ..dependencies import legacy_input
from ..pms_api_rest_utils import pms_api_check_access
from ..router import legacy_route
from ..schemas.pms_notification import PmsNotificationInfo, PmsNotificationSearch

SERVICE = "pms.notification.service"


@legacy_route(
    "GET", ["/notifications/reservations-to-assign"], response_model=PmsNotificationInfo
)
async def get_reservations_to_assign_notifications(
    env: AuthenticatedEnv,
    pms_notification_search: Annotated[
        PmsNotificationSearch, Depends(legacy_input(PmsNotificationSearch))
    ],
):
    return env[SERVICE].get_reservations_to_assign_notifications(
        pms_notification_search
    )


class PmsNotificationService(models.AbstractModel):
    _name = "pms.notification.service"
    _description = "Legacy PMS API service: notifications"

    @api.private
    def get_reservations_to_assign_notifications(self, pms_notification_search):
        if not pms_notification_search.pmsPropertyId:
            return 0
        pms_api_check_access(
            user=self.env.user,
            records=self.env["pms.property"]
            .sudo()
            .browse(pms_notification_search.pmsPropertyId),
        )
        num_reservation_ids_to_assign = (
            self.env["pms.reservation"]
            .sudo()
            .search_count(
                [
                    # this domain should be the same as folio service
                    # for unassigned reservations
                    ("pms_property_id", "=", pms_notification_search.pmsPropertyId),
                    ("checkin", ">=", fields.Date.today()),
                    ("to_assign", "=", True),
                    ("state", "in", ("draft", "confirm", "arrival_delayed")),
                    ("reservation_type", "!=", "out"),
                ],
            )
        )
        return PmsNotificationInfo(
            numReservationsToAssign=num_reservation_ids_to_assign
        )
