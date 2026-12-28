# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import base64
from typing import Annotated

from fastapi import Depends

from odoo import api, fields, models

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv
from odoo.addons.pms_fastapi_legacy.dependencies import legacy_input
from odoo.addons.pms_fastapi_legacy.pms_api_rest_utils import pms_api_check_access
from odoo.addons.pms_fastapi_legacy.router import legacy_route
from odoo.addons.pms_fastapi_legacy.schemas.pms_report import (
    PmsReportSearchParam,
    PmsTransactionReportOutput,
)

from ..router import l10n_es_router

SERVICE = "pms.property.service"


@legacy_route(
    "GET",
    ["/properties/ine-report"],
    response_model=PmsTransactionReportOutput,
    router=l10n_es_router,
)
async def ine_report(
    env: AuthenticatedEnv,
    pms_report_search_param: Annotated[
        PmsReportSearchParam, Depends(legacy_input(PmsReportSearchParam))
    ],
):
    return env[SERVICE].ine_report(pms_report_search_param)


@legacy_route(
    "GET",
    ["/properties/traveller-report"],
    response_model=PmsTransactionReportOutput,
    router=l10n_es_router,
)
async def transactions_report(
    env: AuthenticatedEnv,
    pms_report_search_param: Annotated[
        PmsReportSearchParam, Depends(legacy_input(PmsReportSearchParam))
    ],
):
    return env[SERVICE].transactions_report(pms_report_search_param)


class PmsPropertyService(models.AbstractModel):
    _inherit = "pms.property.service"

    @api.private
    def ine_report(self, pms_report_search_param):
        pms_property_id = pms_report_search_param.pmsPropertyId
        date_from = fields.Date.from_string(pms_report_search_param.dateFrom)
        date_to = fields.Date.from_string(pms_report_search_param.dateTo)
        pms_api_check_access(
            user=self.env.user,
            records=self.env["pms.property"]
            .sudo()
            .search([("id", "=", pms_property_id)]),
        )
        report_wizard = (
            self.env["pms.ine.wizard"]
            .sudo()
            .create(
                {
                    "start_date": date_from,
                    "end_date": date_to,
                    "pms_property_id": pms_property_id,
                }
            )
        )
        report_wizard.ine_generate_xml()
        # file_name is INE_<date_from_MONTH>_<date_from_YEAR>.xml
        file_name = (
            "INE_" + date_from.strftime("%m") + "_" + date_from.strftime("%Y") + ".xml"
        )
        return PmsTransactionReportOutput(
            fileName=file_name, binary=report_wizard.txt_binary
        )

    @api.private
    def transactions_report(self, pms_report_search_param):
        pms_property_id = pms_report_search_param.pmsPropertyId
        pms_property = self.env["pms.property"].sudo().browse(pms_property_id)
        pms_api_check_access(user=self.env.user, records=pms_property)
        date_from = fields.Date.from_string(pms_report_search_param.dateFrom)
        report_wizard = (
            self.env["traveller.report.wizard"]
            .sudo()
            .create(
                {
                    "date_target": date_from,
                    "pms_property_id": pms_property_id,
                }
            )
        )
        content = report_wizard.generate_checkin_list(
            pms_property_id=pms_property_id,
            date_target=date_from,
        )
        file_name = pms_property.institution_property_id + ".999"
        base64EncodedStr = base64.b64encode(str.encode(content))
        return PmsTransactionReportOutput(fileName=file_name, binary=base64EncodedStr)
