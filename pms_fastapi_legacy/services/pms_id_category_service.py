from odoo import api, models

from odoo.addons.pms_fastapi.dependencies import PublicEnv

from ..router import legacy_route
from ..schemas.pms_id_category import PmsIdCategoryInfo

SERVICE = "pms.id.category.service"


@legacy_route("GET", ["/id-categories/"], response_model=list[PmsIdCategoryInfo])
async def get_id_categories(env: PublicEnv):
    return env[SERVICE].get_id_categories()


class PmsIdCategoryService(models.AbstractModel):
    _name = "pms.id.category.service"
    _description = "Legacy PMS API service: id-categories"

    @api.private
    def get_id_categories(self):
        result_id_categories = []
        for id_category in (
            self.env["res.partner.id_category"].sudo().search([], order="priority asc")
        ):
            result_id_categories.append(
                PmsIdCategoryInfo(
                    id=id_category.id,
                    documentType=id_category.name,
                    code=id_category.code,
                    countryIds=id_category.country_ids.mapped("id"),
                )
            )
        return result_id_categories
