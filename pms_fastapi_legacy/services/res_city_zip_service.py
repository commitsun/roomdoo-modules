from typing import Annotated

from fastapi import Depends

from odoo import api, models

from odoo.addons.pms_fastapi.dependencies import PublicEnv

from ..dependencies import legacy_input
from ..router import legacy_route
from ..schemas.res_city_zip import ResCityZipInfo, ResCityZipSearchParam

SERVICE = "res.city.zip.service"


@legacy_route("GET", ["/zips/"], response_model=list[ResCityZipInfo])
async def get_address_data(
    env: PublicEnv,
    zip_search_param: Annotated[
        ResCityZipSearchParam, Depends(legacy_input(ResCityZipSearchParam))
    ],
):
    return env[SERVICE].get_address_data(zip_search_param)


@legacy_route("GET", ["/zips/{res_city_zip}"], response_model=ResCityZipInfo)
async def get_address_data_by_zip(env: PublicEnv, res_city_zip: str):
    return env[SERVICE].get_address_data_by_zip(res_city_zip)


class ResCityZipService(models.AbstractModel):
    _name = "res.city.zip.service"
    _description = "Legacy PMS API service: zips"

    @api.private
    def get_address_data(self, zip_search_param):
        result_res_zip = []
        if not zip_search_param.address:
            return result_res_zip
        res_zip = (
            self.env["res.city.zip"]
            .sudo()
            .search(
                [
                    "|",
                    "|",
                    "|",
                    ("name", "=like", f"{zip_search_param.address}%"),
                    ("city_id.name", "ilike", zip_search_param.address),
                    ("state_id.name", "ilike", zip_search_param.address),
                    ("country_id.name", "ilike", zip_search_param.address),
                ],
                limit=10,
            )
        )

        if res_zip:
            for address in res_zip:
                result_res_zip.append(
                    ResCityZipInfo(
                        resZipId=address.id,
                        cityId=address.city_id.name if address.city_id else None,
                        stateId=address.state_id.id if address.state_id else None,
                        stateName=address.state_id.name if address.state_id else None,
                        countryId=address.country_id.id if address.country_id else None,
                        zipCode=address.name if address.name else None,
                    )
                )
        return result_res_zip

    @api.private
    def get_address_data_by_zip(self, res_city_zip):
        res_zip = self.env["res.city.zip"].sudo().search([("name", "=", res_city_zip)])
        if len(res_zip) > 1:
            res_zip = res_zip[0]
        if res_zip:
            return ResCityZipInfo(
                cityId=res_zip.city_id.name,
                stateId=res_zip.state_id.id,
                countryId=res_zip.country_id.id,
            )
        else:
            return ResCityZipInfo()
