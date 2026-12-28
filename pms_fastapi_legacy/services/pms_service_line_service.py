from datetime import datetime
from typing import Annotated

from fastapi import Depends

from odoo import _, api, models
from odoo.exceptions import MissingError

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv

from ..dependencies import legacy_input
from ..pms_api_rest_utils import pms_api_check_access
from ..router import legacy_route
from ..schemas.pms_service_line import PmsServiceLineInfo

SERVICE = "pms.service.line.service"


@legacy_route(
    "GET", ["/service-lines/{service_line_id:int}"], response_model=PmsServiceLineInfo
)
async def get_service_line(env: AuthenticatedEnv, service_line_id: int):
    return env[SERVICE].get_service_line(service_line_id)


@legacy_route("PATCH", ["/service-lines/p/{service_line_id:int}"])
async def update_service_line(
    env: AuthenticatedEnv,
    service_line_id: int,
    pms_service_line_info_data: Annotated[
        PmsServiceLineInfo, Depends(legacy_input(PmsServiceLineInfo))
    ],
):
    return env[SERVICE].update_service_line(service_line_id, pms_service_line_info_data)


@legacy_route("DELETE", ["/service-lines/{service_line_id:int}"])
async def delete_service_line(env: AuthenticatedEnv, service_line_id: int):
    return env[SERVICE].delete_service_line(service_line_id)


class PmsServiceLineService(models.AbstractModel):
    _name = "pms.service.line.service"
    _description = "Legacy PMS API service: service-lines"

    @api.private
    def get_service_line(self, service_line_id):
        service_line = self.env["pms.service.line"].sudo().browse(service_line_id)
        if not service_line.exists():
            raise MissingError(_("Service line not found"))
        pms_api_check_access(user=self.env.user, records=service_line)

        return PmsServiceLineInfo(
            id=service_line.id,
            date=datetime.combine(service_line.date, datetime.min.time()).isoformat(),
            priceUnit=round(service_line.price_unit, 2),
            discount=round(service_line.discount, 2),
            quantity=service_line.day_qty,
        )

    @api.private
    def update_service_line(self, service_line_id, pms_service_line_info_data):
        service_line = self.env["pms.service.line"].sudo().browse(service_line_id)
        if not service_line.exists():
            raise MissingError(_("Service line not found"))
        pms_api_check_access(user=self.env.user, records=service_line)
        vals = {}
        if service_line:
            if pms_service_line_info_data.date:
                vals["date"] = datetime.strptime(
                    pms_service_line_info_data.date, "%Y-%m-%d"
                ).date()
            if pms_service_line_info_data.discount is not None:
                vals["discount"] = pms_service_line_info_data.discount
            if pms_service_line_info_data.quantity is not None:
                vals["day_qty"] = pms_service_line_info_data.quantity
            if pms_service_line_info_data.priceUnit is not None:
                vals["price_unit"] = pms_service_line_info_data.priceUnit
            service_line.write(vals)
        else:
            raise MissingError(_("Service line not found"))

    @api.private
    def delete_service_line(self, service_line_id):
        # esto tb podría ser con un browse
        service_line = self.env["pms.service.line"].sudo().browse(service_line_id)
        if not service_line.exists():
            raise MissingError(_("Service line not found"))
        pms_api_check_access(user=self.env.user, records=service_line)
        service_line.unlink()
