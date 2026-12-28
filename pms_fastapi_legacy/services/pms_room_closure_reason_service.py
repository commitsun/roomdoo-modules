from odoo import api, models

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv

from ..pms_api_rest_utils import pms_api_check_access
from ..router import legacy_route
from ..schemas.pms_room_closure_reason import PmsRoomClosureReasonInfo

SERVICE = "pms.closure.reason.service"


@legacy_route(
    "GET", ["/room-closure-reasons/"], response_model=list[PmsRoomClosureReasonInfo]
)
async def get_closure_reasons(env: AuthenticatedEnv):
    return env[SERVICE].get_closure_reasons()


class PmsClosureReasonService(models.AbstractModel):
    _name = "pms.closure.reason.service"
    _description = "Legacy PMS API service: room-closure-reasons"

    @api.private
    def get_closure_reasons(self):
        closure_reasons_result = []
        closure_reasons = self.env["room.closure.reason"].sudo().search([])
        pms_api_check_access(user=self.env.user, records=closure_reasons)
        for clousure_reason in closure_reasons:
            closure_reasons_result.append(
                PmsRoomClosureReasonInfo(
                    id=clousure_reason.id,
                    name=clousure_reason.name,
                    description=clousure_reason.description or None,
                )
            )
        return closure_reasons_result
