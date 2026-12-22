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
from odoo.addons.pms_fastapi.schemas.supplier import (
    SUPPLIER_ORDER_MAPPING,
    SupplierOrderField,
    SupplierSearch,
    SupplierSummary,
)

ContactOrderDependency = create_order_dependency(
    SupplierOrderField, SUPPLIER_ORDER_MAPPING, ["name"]
)


@pms_api_router.get(
    "/suppliers", response_model=PagedCollection[SupplierSummary], tags=["contact"]
)
async def list_suppliers(
    env: AuthenticatedEnv,
    filters: Annotated[SupplierSearch, Depends()],
    paging: Annotated[Paging, Depends(paging)],
    orderBy: Annotated[str, Depends(ContactOrderDependency)],
) -> PagedCollection[SupplierSummary]:
    """Get the list of the suppliers"""
    helper = env["pms_api_supplier.supplier_router.helper"].new()
    count, suppliers = helper._search(paging, filters, orderBy)

    return PagedCollection[SupplierSummary](
        count=count,
        items=helper.listed(
            [SupplierSummary.from_res_partner(supplier) for supplier in suppliers]
        ),
    )


class PmsApiSupplierRouterHelper(models.AbstractModel):
    _name = "pms_api_supplier.supplier_router.helper"
    _inherit = "pms_api_contact.contact_router.helper"
    _description = "Pms api supplier Service Helper"

    def _get_domain_adapter(self):
        res = super()._get_domain_adapter()
        if res is None:
            res = []
        res = expression.AND([res, [("supplier_rank", ">", 0)]])
        return res
