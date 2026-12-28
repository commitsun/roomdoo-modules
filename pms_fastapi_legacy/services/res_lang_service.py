from odoo import api, models

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv

from ..router import legacy_route
from ..schemas.res_lang import PmsResLangInfo

SERVICE = "res.lang.service"


@legacy_route("GET", ["/languages/"], response_model=list[PmsResLangInfo])
async def get_partners(env: AuthenticatedEnv):
    return env[SERVICE].get_partners()


class ReslANGService(models.AbstractModel):
    _name = "res.lang.service"
    _description = "Legacy PMS API service: languages"

    @api.private
    def get_partners(self):
        result_langs = []
        ResLangInfo = PmsResLangInfo
        languages = self.env["res.lang"].sudo().get_installed()
        for lang in languages:
            result_langs.append(
                ResLangInfo(
                    code=lang[0],
                    name=lang[1],
                )
            )
        return result_langs
