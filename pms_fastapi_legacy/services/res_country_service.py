from odoo import api, models

from odoo.addons.pms_fastapi.dependencies import PublicEnv

from ..router import legacy_route
from ..schemas.res_country import PmsResCountriesInfo, PmsResCountryStatesInfo

SERVICE = "res.country.service"


@legacy_route("GET", ["/countries/"], response_model=list[PmsResCountriesInfo])
async def get_countries(env: PublicEnv):
    return env[SERVICE].get_countries()


@legacy_route(
    "GET",
    ["/countries/{country_id:int}/country-states"],
    response_model=list[PmsResCountryStatesInfo],
)
async def get_states(env: PublicEnv, country_id: int):
    return env[SERVICE].get_states(country_id)


class ResCountryService(models.AbstractModel):
    _name = "res.country.service"
    _description = "Legacy PMS API service: countries"

    @api.private
    def get_countries(self):
        result_countries = []
        ResCountriesInfo = PmsResCountriesInfo
        for country in self.env["res.country"].sudo().search([]):
            result_countries.append(
                ResCountriesInfo(
                    id=country.id,
                    name=country.name,
                    code=country.code if country.code else None,
                )
            )
        return result_countries

    @api.private
    def get_states(self, country_id):
        result_country_states = []
        ResCountryStatesInfo = PmsResCountryStatesInfo
        for country_states in (
            self.env["res.country.state"]
            .sudo()
            .search([("country_id", "=", country_id)])
        ):
            result_country_states.append(
                ResCountryStatesInfo(
                    id=country_states.id,
                    name=country_states.name,
                )
            )
        return result_country_states
