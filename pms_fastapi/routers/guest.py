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
from odoo.addons.pms_fastapi.schemas.base import PmsBaseModel
from odoo.addons.pms_fastapi.schemas.guest import (
    GUEST_ORDER_MAPPING,
    GuestOrderField,
    GuestSearch,
    GuestSummary,
)

ContactOrderDependency = create_order_dependency(
    GuestOrderField, GUEST_ORDER_MAPPING, ["name"]
)


@pms_api_router.get(
    "/guests", response_model=PagedCollection[GuestSummary], tags=["contact"]
)
async def list_guests(
    env: AuthenticatedEnv,
    filters: Annotated[GuestSearch, Depends()],
    paging: Annotated[Paging, Depends(paging)],
    orderBy: Annotated[str, Depends(ContactOrderDependency)],
) -> PagedCollection[GuestSummary]:
    """Get the list of the guests"""
    helper = env["pms_api_guest.guest_router.helper"].new()
    count, guests = helper._search(paging, filters, orderBy)

    return PagedCollection[GuestSummary](
        count=count,
        items=helper.listed([GuestSummary.from_res_partner(guest) for guest in guests]),
    )


class PmsApiGuestRouterHelper(models.AbstractModel):
    _name = "pms_api_guest.guest_router.helper"
    _inherit = "pms_api_contact.contact_router.helper"
    _description = "Pms api guest Service Helper"

    def _get_domain_adapter(self):
        res = super()._get_domain_adapter()
        if res is None:
            res = []
        # Guests are data of the properties they stayed at: whatever the
        # filters, only those who stayed at a property of the user are listed.
        res = expression.AND(
            [
                res,
                [("pms_checkin_partner_ids", "!=", False)],
                [
                    (
                        "pms_checkin_partner_ids.pms_property_id",
                        "in",
                        self.env.user.pms_property_ids.ids,
                    )
                ],
            ]
        )
        return res

    def _search(self, paging, params, order):
        PmsBaseModel.pms_api_check_property_access(self.env.user, params.pmsPropertyId)
        return super()._search(paging, params, order)

    def count(self, params=None):
        if params:
            PmsBaseModel.pms_api_check_property_access(
                self.env.user, params.pmsPropertyId
            )
        return super().count(params)
