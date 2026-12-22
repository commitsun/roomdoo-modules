from typing import Annotated

from fastapi import Depends

from odoo import models
from odoo.osv import expression

from odoo.addons.fastapi.dependencies import (
    paging,
)
from odoo.addons.fastapi.schemas import PagedCollection, Paging
from odoo.addons.pms_fastapi.dependencies import (
    AuthenticatedEnv,
    create_order_dependency,
)
from odoo.addons.pms_fastapi.models.fastapi_endpoint import pms_api_router
from odoo.addons.pms_fastapi.schemas.agency import (
    AGENCY_ORDER_MAPPING,
    AgencyOrderField,
    AgencySearch,
    AgencySummary,
)

ContactOrderDependency = create_order_dependency(
    AgencyOrderField, AGENCY_ORDER_MAPPING, ["name"]
)


@pms_api_router.get(
    "/agencies", response_model=PagedCollection[AgencySummary], tags=["contact"]
)
async def list_agencies(
    env: AuthenticatedEnv,
    filters: Annotated[AgencySearch, Depends()],
    paging: Annotated[Paging, Depends(paging)],
    orderBy: Annotated[str, Depends(ContactOrderDependency)],
) -> PagedCollection[AgencySummary]:
    """Get the list of the agencies"""
    helper = env["pms_api_agency.agency_router.helper"].new()
    count, agencies = helper._search(paging, filters, orderBy)

    return PagedCollection[AgencySummary](
        count=count,
        items=helper.listed(
            [AgencySummary.from_res_partner(agency) for agency in agencies]
        ),
    )


class PmsApiAgencyRouterHelper(models.AbstractModel):
    _name = "pms_api_agency.agency_router.helper"
    _inherit = "pms_api_contact.contact_router.helper"
    _description = "Pms api agency Service Helper"

    def _get_domain_adapter(self):
        res = super()._get_domain_adapter()
        if res is None:
            res = []
        res = expression.AND([res, [("is_agency", "=", True)]])
        return res
