from typing import Annotated

from fastapi import Depends

from odoo import _, api, models
from odoo.exceptions import MissingError

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv

from ..dependencies import legacy_input
from ..pms_api_rest_utils import pms_api_check_access
from ..router import legacy_route
from ..schemas.pms_cancelation_rule import (
    PmsCancelationRuleInfo,
    PmsCancelationRuleSearchParam,
)

SERVICE = "pms.cancelation.rule.service"


@legacy_route(
    "GET", ["/cancelation-rules/"], response_model=list[PmsCancelationRuleInfo]
)
async def get_cancelation_rules(
    env: AuthenticatedEnv,
    cancelation_rule_search_param: Annotated[
        PmsCancelationRuleSearchParam,
        Depends(legacy_input(PmsCancelationRuleSearchParam)),
    ],
):
    return env[SERVICE].get_cancelation_rules(cancelation_rule_search_param)


@legacy_route(
    "GET",
    ["/cancelation-rules/{cancelation_rule_id:int}"],
    response_model=PmsCancelationRuleInfo,
)
async def get_cancelation_rule(env: AuthenticatedEnv, cancelation_rule_id: int):
    return env[SERVICE].get_cancelation_rule(cancelation_rule_id)


class PmsCancelationRuleService(models.AbstractModel):
    _name = "pms.cancelation.rule.service"
    _description = "Legacy PMS API service: cancelation-rules"

    @api.private
    def get_cancelation_rules(self, cancelation_rule_search_param):
        domain = []
        if cancelation_rule_search_param.pricelistId:
            domain.append(
                ("pricelist_ids", "in", [cancelation_rule_search_param.pricelistId])
            )
        if cancelation_rule_search_param.pmsPropertyId:
            domain.extend(
                [
                    "|",
                    (
                        "pms_property_ids",
                        "in",
                        [cancelation_rule_search_param.pmsPropertyId],
                    ),
                    ("pms_property_ids", "=", False),
                ]
            )
        result_cancelation_rules = []
        cancelation_rules = self.env["pms.cancelation.rule"].sudo().search(domain)
        pms_api_check_access(user=self.env.user, records=cancelation_rules)
        for cancelation_rule in cancelation_rules:
            result_cancelation_rules.append(
                PmsCancelationRuleInfo(
                    id=cancelation_rule.id,
                    name=cancelation_rule.name,
                )
            )
        return result_cancelation_rules

    @api.private
    def get_cancelation_rule(self, cancelation_rule_id):
        cancelation_rule = (
            self.env["pms.cancelation.rule"]
            .sudo()
            .search([("id", "=", cancelation_rule_id)])
        )
        if cancelation_rule:
            pms_api_check_access(user=self.env.user, records=cancelation_rule)
            return PmsCancelationRuleInfo(
                id=cancelation_rule.id,
                name=cancelation_rule.name,
            )
        else:
            raise MissingError(_("Cancelation Rule not found"))
