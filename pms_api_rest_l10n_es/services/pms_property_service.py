# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import base64

from odoo import fields

from odoo.addons.base_rest import restapi
from odoo.addons.base_rest_datamodel.restapi import Datamodel
from odoo.addons.component.core import Component
from odoo.addons.pms_api_rest.pms_api_rest_utils import pms_api_check_access


class PmsPropertyService(Component):
    _inherit = "pms.property.service"

    @restapi.method(
        [
            (
                [
                    "/ine-report",
                ],
                "GET",
            )
        ],
        input_param=Datamodel("pms.report.search.param", is_list=False),
        output_param=Datamodel("pms.report", is_list=False),
        auth="jwt_api_pms",
    )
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
        PmsResponse = self.env.datamodels["pms.report"]
        return PmsResponse(fileName=file_name, binary=report_wizard.txt_binary)

    @restapi.method(
        [
            (
                [
                    "/traveller-report",
                ],
                "GET",
            )
        ],
        input_param=Datamodel("pms.report.search.param", is_list=False),
        output_param=Datamodel("pms.report", is_list=False),
        auth="jwt_api_pms",
    )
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
        PmsResponse = self.env.datamodels["pms.report"]
        return PmsResponse(fileName=file_name, binary=base64EncodedStr)
