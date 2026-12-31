from odoo import api, models

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv

from ..router import legacy_route
from ..schemas.res_partner_category import ResPartnerCategoryInfo

SERVICE = "res.partner.category.service"


@legacy_route("GET", ["/categories/"], response_model=list[ResPartnerCategoryInfo])
async def get_categories(env: AuthenticatedEnv):
    return env[SERVICE].get_categories()


class PmsPartnerCategoriesService(models.AbstractModel):
    _name = "res.partner.category.service"
    _description = "Legacy PMS API service: categories"

    @api.private
    def get_categories(self):
        result_categories = []
        for category in (
            self.env["res.partner.category"]
            .sudo()
            .search([("is_used_in_checkin", "=", True)])
        ):
            result_categories.append(
                ResPartnerCategoryInfo(
                    id=category.id,
                    name=category.name,
                    parentId=category.parent_id.id if category.parent_id.id else 0,
                )
            )
        return result_categories
