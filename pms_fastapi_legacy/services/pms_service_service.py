import logging
from datetime import datetime
from typing import Annotated

from fastapi import Depends

from odoo import _, api, fields, models
from odoo.exceptions import MissingError

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv

from ..dependencies import legacy_input
from ..pms_api_rest_utils import pms_api_check_access
from ..router import legacy_route
from ..schemas.pms_report import PmsReportSearchParam, PmsTransactionReportOutput
from ..schemas.pms_service import PmsServiceInfo
from ..schemas.pms_service_line import PmsServiceLineInfo

SERVICE = "pms.service.service"


@legacy_route("GET", ["/services/{service_id:int}"], response_model=PmsServiceInfo)
async def get_service(env: AuthenticatedEnv, service_id: int):
    return env[SERVICE].get_service(service_id)


@legacy_route("PATCH", ["/services/p/{service_id:int}"])
async def update_service(
    env: AuthenticatedEnv,
    service_id: int,
    service_data: Annotated[PmsServiceInfo, Depends(legacy_input(PmsServiceInfo))],
):
    return env[SERVICE].update_service(service_id, service_data)


@legacy_route("DELETE", ["/services/{service_id:int}"])
async def delete_service(env: AuthenticatedEnv, service_id: int):
    return env[SERVICE].delete_service(service_id)


@legacy_route(
    "GET",
    ["/services/{service_id:int}/service-lines"],
    response_model=list[PmsServiceLineInfo],
)
async def get_service_lines(env: AuthenticatedEnv, service_id: int):
    return env[SERVICE].get_service_lines(service_id)


@legacy_route(
    "GET", ["/services/services-report"], response_model=PmsTransactionReportOutput
)
async def services_report(
    env: AuthenticatedEnv,
    pms_report_search_param: Annotated[
        PmsReportSearchParam, Depends(legacy_input(PmsReportSearchParam))
    ],
):
    return env[SERVICE].services_report(pms_report_search_param)


_logger = logging.getLogger(__name__)


class PmsServiceService(models.AbstractModel):
    _name = "pms.service.service"
    _description = "Legacy PMS API service: services"

    @api.private
    def get_service(self, service_id):
        service = self.env["pms.service"].sudo().browse(service_id)
        if not service:
            raise MissingError(_("Service not found"))
        pms_api_check_access(user=self.env.user, records=service)
        lines = [
            PmsServiceLineInfo(
                id=line.id,
                date=datetime.combine(line.date, datetime.min.time()).isoformat(),
                priceUnit=line.price_unit,
                discount=line.discount,
                quantity=line.day_qty,
            )
            for line in service.service_line_ids
        ]
        return PmsServiceInfo(
            id=service.id,
            name=service.name,
            productId=service.product_id.id,
            quantity=service.product_qty,
            priceTotal=round(service.price_total, 2),
            priceSubtotal=round(service.price_subtotal, 2),
            priceTaxes=round(service.price_tax, 2),
            discount=round(service.discount, 2),
            isBoardService=service.is_board_service,
            serviceLines=lines,
        )

    @api.private
    def update_service(self, service_id, service_data):
        service = self.env["pms.service"].sudo().browse(service_id)
        if not service.exists():
            raise MissingError(_("Service not found"))
        pms_api_check_access(user=self.env.user, records=service)
        vals = {}
        if service_data.serviceLines:
            cmds_lines = []
            date_list = []
            for line_data in service_data.serviceLines:
                date_line = datetime.strptime(line_data.date, "%Y-%m-%d").date()
                date_list.append(date_line)
                service_line = service.service_line_ids.filtered(
                    lambda line, date_line=date_line: line.date == date_line
                )
                # 1- update values in existing lines
                if service_line:
                    line_vals = self._get_service_lines_mapped(line_data, service_line)
                    cmds_lines.append((1, service_line.id, line_vals))
                # 2- create new lines
                else:
                    line_vals = self._get_service_lines_mapped(line_data)
                    line_vals["date"] = line_data.date
                    cmds_lines.append((0, False, line_vals))
            # 3- delete old lines:
            for line in service.service_line_ids.filtered(
                lambda service_line: service_line.date not in date_list
            ):
                cmds_lines.append((2, line.id))
            if cmds_lines:
                vals["service_line_ids"] = cmds_lines
        _logger.info(vals)
        if vals:
            service.write(vals)

    def _get_service_lines_mapped(self, origin_data, service_line=False):
        # Return dict witch reservation.lines values (only modified if line exist,
        # or all pass values if line not exist)
        line_vals = {}
        if origin_data.priceUnit is not None and (
            not service_line or origin_data.priceUnit != service_line.price_unit
        ):
            line_vals["price_unit"] = origin_data.priceUnit
        if origin_data.discount is not None and (
            not service_line or origin_data.discount != service_line.discount
        ):
            line_vals["discount"] = origin_data.discount
        if origin_data.quantity is not None and (
            not service_line or origin_data.quantity != service_line.day_qty
        ):
            line_vals["day_qty"] = origin_data.quantity
        return line_vals

    @api.private
    def delete_service(self, service_id):
        service = self.env["pms.service"].sudo().browse(service_id)
        if not service.exists():
            raise MissingError(_("Service not found"))
        pms_api_check_access(user=self.env.user, records=service)
        service.unlink()

    @api.private
    def get_service_lines(self, service_id):
        service = self.env["pms.service"].sudo().browse(service_id)
        if not service.exists():
            raise MissingError(_("Service not found"))
        pms_api_check_access(user=self.env.user, records=service)
        result_service_lines = []
        for service_line in service.service_line_ids:
            result_service_lines.append(
                PmsServiceLineInfo(
                    id=service_line.id,
                    date=datetime.combine(
                        service_line.date, datetime.min.time()
                    ).isoformat(),
                    priceUnit=round(service_line.price_unit, 2),
                    discount=round(service_line.discount, 2),
                    quantity=service_line.day_qty,
                )
            )
        return result_service_lines

    @api.private
    def services_report(self, pms_report_search_param):
        pms_property_id = pms_report_search_param.pmsPropertyId
        fields.Date.from_string(pms_report_search_param.dateFrom)
        fields.Date.from_string(pms_report_search_param.dateTo)
        pms_api_check_access(
            user=self.env.user,
            records=self.env["pms.property"].sudo().browse(pms_property_id),
        )
        query = self.env.ref("pms_fastapi_legacy.sql_export_services").sudo()
        if not query:
            raise MissingError(_("SQL query not found"))
        report_wizard = (
            self.env["sql.file.wizard"].sudo().create({"sql_export_id": query.id})
        )
        charge_params = {
            "x_date_from": pms_report_search_param.dateFrom,
            "x_date_to": pms_report_search_param.dateTo,
            "x_pms_property_id": pms_property_id,
        }
        # The values of the parameters are written by name
        values = {
            prop["name"]: charge_params[prop["string"]]
            for prop in query.query_properties_definition
            if prop["string"] in charge_params
        }
        report_wizard.write({"query_properties": values})
        report_wizard.export_sql()
        file_name = report_wizard.file_name
        base64EncodedStr = report_wizard.binary_file
        PmsResponse = PmsTransactionReportOutput
        return PmsResponse(fileName=file_name, binary=base64EncodedStr)
