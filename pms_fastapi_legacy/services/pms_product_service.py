from typing import Annotated

from fastapi import Depends

from odoo import _, api, models
from odoo.exceptions import MissingError

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv

from ..dependencies import legacy_input
from ..pms_api_rest_utils import pms_api_check_access
from ..router import legacy_route
from ..schemas.pms_product import PmProductInfo, PmsProductSearchParam

SERVICE = "pms.product.service"


@legacy_route("GET", ["/products/"], response_model=list[PmProductInfo])
async def get_products(
    env: AuthenticatedEnv,
    product_search_param: Annotated[
        PmsProductSearchParam, Depends(legacy_input(PmsProductSearchParam))
    ],
):
    return env[SERVICE].get_products(product_search_param)


@legacy_route("GET", ["/products/{product_id:int}"], response_model=PmProductInfo)
async def get_product(
    env: AuthenticatedEnv,
    product_id: int,
    product_search_param: Annotated[
        PmsProductSearchParam, Depends(legacy_input(PmsProductSearchParam))
    ],
):
    return env[SERVICE].get_product(product_id, product_search_param)


@legacy_route(
    "GET", ["/products/restricted/{product_id:int}"], response_model=PmProductInfo
)
async def get_product_restricted(env: AuthenticatedEnv, product_id: int):
    return env[SERVICE].get_product_restricted(product_id)


class PmsProductService(models.AbstractModel):
    _name = "pms.product.service"
    _description = "Legacy PMS API service: products"

    @api.private
    def get_products(self, product_search_param):
        domain = [("sale_ok", "=", True), ("is_pms_available", "=", True)]
        if product_search_param.name:
            domain.append(("name", "ilike", product_search_param.name))
        if product_search_param.pmsPropertyId:
            domain.extend(
                [
                    "|",
                    (
                        "pms_property_ids",
                        "in",
                        product_search_param.pmsPropertyId,
                    ),
                    ("pms_property_ids", "=", False),
                ]
            )
        result_products = []
        PmsProductInfo = PmProductInfo
        products = self.env["product.product"].sudo().search(domain)
        pms_api_check_access(user=self.env.user, records=products)
        for product in products:
            result_products.append(
                PmsProductInfo(
                    id=product.id,
                    name=product.name,
                    perDay=product.per_day,
                    perPerson=product.per_person,
                    consumedOn=product.consumed_on,
                )
            )
        return result_products

    @api.private
    def get_product(self, product_id, product_search_param):
        product = self.env["product.product"].sudo().browse(product_id)
        if product.exists() and product.sale_ok:
            pms_api_check_access(user=self.env.user, records=product)
            PmsProductInfo = PmProductInfo
            return PmsProductInfo(
                id=product.id,
                name=product.name,
                perDay=product.per_day,
                perPerson=product.per_person,
            )
        else:
            raise MissingError(_("Product not found"))

    @api.private
    def get_product_restricted(self, product_id, product_search_param):
        product = self.env["product.product"].sudo().browse(product_id)
        if product.exists() and product.sale_ok:
            pms_api_check_access(user=self.env.user, records=product)
            PmsProductInfo = PmProductInfo
            return PmsProductInfo(
                id=product.id,
                name=product.name,
                perDay=product.per_day,
                perPerson=product.per_person,
            )
        else:
            raise MissingError(_("Product not found"))
