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
from odoo.addons.pms_fastapi.schemas.customer import (
    CUSTOMER_ORDER_MAPPING,
    CustomerOrderField,
    CustomerSearch,
    CustomerSummary,
)

ContactOrderDependency = create_order_dependency(
    CustomerOrderField, CUSTOMER_ORDER_MAPPING, ["name"]
)


@pms_api_router.get(
    "/customers", response_model=PagedCollection[CustomerSummary], tags=["contact"]
)
async def list_customers(
    env: AuthenticatedEnv,
    filters: Annotated[CustomerSearch, Depends()],
    paging: Annotated[Paging, Depends(paging)],
    orderBy: Annotated[str, Depends(ContactOrderDependency)],
) -> PagedCollection[CustomerSummary]:
    """Get the list of the customers"""
    helper = env["pms_api_customer.customer_router.helper"].new()
    count, customers = helper._search(paging, filters, orderBy)

    return PagedCollection[CustomerSummary](
        count=count,
        items=helper.listed(
            [CustomerSummary.from_res_partner(customer) for customer in customers]
        ),
    )


class PmsApiCustomerRouterHelper(models.AbstractModel):
    _name = "pms_api_customer.customer_router.helper"
    _inherit = "pms_api_contact.contact_router.helper"
    _description = "Pms api customer Service Helper"

    def _get_domain_adapter(self):
        res = super()._get_domain_adapter()
        if res is None:
            res = []
        res = expression.AND([res, [("customer_rank", ">", 0)]])
        return res
