from enum import Enum
from typing import Annotated

from fastapi import Query
from fastapi.params import Query as QueryType
from pydantic import Field

from odoo import api
from odoo.fields import Domain

from odoo.addons.pms_fastapi.schemas.base import BaseSearch, SearchText
from odoo.addons.pms_fastapi.schemas.contact import ContactBase

from .base import CurrencyAmount


class SupplierOrderField(str, Enum):
    name = "name"
    country = "country"
    email = "email"


SUPPLIER_ORDER_MAPPING = {
    "name": "complete_name",
    "country": "country_id",
    "email": "email",
}


class SupplierSummary(ContactBase):
    email: str = ""
    vat: str
    totalInvoiced: CurrencyAmount = Field(
        description="Total invoiced in the last 12 months"
    )

    @classmethod
    def from_res_partner(cls, partner):
        data = cls.parse_common_fields(partner)
        data["email"] = partner.email or ""
        data["vat"] = partner.vat or ""
        data["totalInvoiced"] = partner.with_context(
            invoice_type="in_invoice"
        ).fastapi_total_invoiced
        data["_decimal_places"] = partner.currency_id.decimal_places
        return cls(**data)


class SupplierSearch(BaseSearch):
    def __init__(
        self,
        pmsPropertyId: int | None = Query(
            default=None,
            description="Filter totalInvoiced by property.",
        ),
        globalSearch: Annotated[
            SearchText,
            Query(
                description="Search across name, email, phone and VAT fields"
                "this value (case-insensitive).",
            ),
        ] = None,
        vat: Annotated[
            SearchText,
            Query(
                description="Search for contacts whose VAT contains this "
                "value (case-insensitive).",
            ),
        ] = None,
        name: Annotated[
            SearchText,
            Query(
                description="Search for contacts whose name contains "
                "this value (case-insensitive).",
            ),
        ] = None,
        phone: Annotated[
            SearchText,
            Query(
                description="Search for contacts whose phones contains this value.",
            ),
        ] = None,
        email: Annotated[
            SearchText,
            Query(
                description="Search for contacts whose email contains this "
                "value (case-insensitive).",
            ),
        ] = None,
        countries: Annotated[
            list[str] | None,
            Query(
                description="Search for contacts whose countries is in the given "
                "list (case-insensitive). Use repeated query parameters, "
                "e.g., ?countries=Spain&countries=France",
            ),
        ] = None,
    ):
        if not isinstance(pmsPropertyId, QueryType):
            self.pmsPropertyId = pmsPropertyId
        else:
            self.pmsPropertyId = None
        self.globalSearch = globalSearch
        self.vat = vat
        self.name = name
        self.email = email
        self.countries = countries
        self.phone = phone

    def to_odoo_domain(self, env: api.Environment) -> Domain:
        domain = Domain.TRUE
        if self.globalSearch:
            domain &= Domain(
                [
                    "|",
                    "|",
                    ("complete_name", "ilike", self.globalSearch),
                    ("email", "ilike", self.globalSearch),
                    ("vat", "ilike", self.globalSearch),
                ]
            )
            phone_domain = [("phone_mobile_search", "ilike", self.globalSearch)]
            domain = Domain.OR([domain, phone_domain])
        if self.vat:
            domain &= Domain("vat", "ilike", self.vat)
        if self.name:
            domain &= Domain("complete_name", "ilike", self.name)
        if self.phone:
            domain &= Domain("phone_mobile_search", "ilike", self.phone)
        if self.email:
            domain &= Domain("email", "ilike", self.email)
        if self.countries:
            subdomains = [[("country_id.name", "ilike", c)] for c in self.countries]
            domain = Domain.AND([domain, Domain.OR(subdomains)])
        return domain

    def to_odoo_context(self, env: api.Environment) -> dict:
        if self.pmsPropertyId:
            return {"pms_property_ids": [self.pmsPropertyId]}
        else:
            return {"pms_property_ids": env.user.pms_property_ids.ids}
