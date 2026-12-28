from datetime import date
from enum import Enum
from typing import Annotated

from fastapi import Query
from fastapi.params import Query as QueryType

from odoo import api
from odoo.fields import Domain

from odoo.addons.pms_fastapi.schemas.base import BaseSearch, SearchText
from odoo.addons.pms_fastapi.schemas.contact import ContactBase
from odoo.addons.pms_fastapi.schemas.id_document import IdDocument


class GuestOrderField(str, Enum):
    name = "name"
    country = "country"


GUEST_ORDER_MAPPING = {
    "name": "complete_name",
    "country": "country_id",
}


class GuestSummary(ContactBase):
    identificationDocuments: list[IdDocument]
    internalNotes: str = ""
    lastReservationDate: date | None = None
    inHouse: bool

    @classmethod
    def from_res_partner(cls, partner):
        data = cls.parse_common_fields(partner)
        data["internalNotes"] = partner.comment or ""
        data["identificationDocuments"] = [
            IdDocument.from_id_number(x) for x in partner.id_numbers
        ]
        data["inHouse"] = partner.in_house
        if partner.last_reservation_id:
            data["lastReservationDate"] = partner.last_reservation_id.checkin
        return cls(**data)


class GuestSearch(BaseSearch):
    def __init__(
        self,
        pmsPropertyId: int | None = Query(
            default=None,
            description="Filter guests of the given property.",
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
        inHouse: bool | None = Query(
            default=False,
            description="Search for contacts in house. Boolean value ",
        ),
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
        checkinDateFrom: Annotated[
            date | None,
            Query(
                description="Search contacts with a checkin between dates "
                "(only works if checkinDateTo is also set)"
            ),
        ] = None,
        checkinDateTo: Annotated[
            date | None,
            Query(
                description="Search contacts with a checkin between dates "
                "(only works if checkinDateFrom is also set)"
            ),
        ] = None,
    ):
        if not isinstance(pmsPropertyId, QueryType):
            self.pmsPropertyId = pmsPropertyId
        else:
            self.pmsPropertyId = None
        if not isinstance(globalSearch, QueryType):
            self.globalSearch = globalSearch
        else:
            self.globalSearch = None

        if not isinstance(name, QueryType):
            self.name = name
        else:
            self.name = None

        if not isinstance(email, QueryType):
            self.email = email
        else:
            self.email = None

        if not isinstance(countries, QueryType):
            self.countries = countries
        else:
            self.countries = None

        if not isinstance(inHouse, QueryType):
            self.inHouse = inHouse
        else:
            self.inHouse = None

        if not isinstance(vat, QueryType):
            self.vat = vat
        else:
            self.vat = None

        if not isinstance(phone, QueryType):
            self.phone = phone
        else:
            self.phone = None

        if not isinstance(checkinDateFrom, QueryType):
            self.checkinDateFrom = checkinDateFrom
        else:
            self.checkinDateFrom = None

        if not isinstance(checkinDateTo, QueryType):
            self.checkinDateTo = checkinDateTo
        else:
            self.checkinDateTo = None

    def to_odoo_domain(self, env: api.Environment) -> Domain:
        domain = Domain.TRUE
        if self.pmsPropertyId:
            domain &= Domain(
                "pms_checkin_partner_ids.pms_property_id", "=", self.pmsPropertyId
            )
        else:
            domain &= Domain(
                "pms_checkin_partner_ids.pms_property_id",
                "in",
                env.user.pms_property_ids.ids,
            )
        if self.globalSearch:
            domain &= Domain(
                [
                    "|",
                    "|",
                    "|",
                    ("complete_name", "ilike", self.globalSearch),
                    ("email", "ilike", self.globalSearch),
                    ("vat", "ilike", self.globalSearch),
                    ("identification_number", "ilike", self.globalSearch),
                ]
            )
            phone_domain = [("phone_mobile_search", "ilike", self.globalSearch)]
            domain = Domain.OR([domain, phone_domain])
        if self.vat:
            id_numbers = (
                env["res.partner.id_number"]
                .sudo()
                .search([("name", "ilike", self.vat)])
            )
            domain &= Domain([("id", "in", id_numbers.mapped("partner_id.id"))])
        if self.inHouse:
            domain &= Domain("in_house", "=", True)
        if self.name:
            domain &= Domain("complete_name", "ilike", self.name)
        if self.phone:
            domain &= Domain("phone_mobile_search", "ilike", self.phone)
        if self.email:
            domain &= Domain("email", "ilike", self.email)
        if self.countries:
            subdomains = [[("country_id.name", "ilike", c)] for c in self.countries]
            domain = Domain.AND([domain, Domain.OR(subdomains)])
        if self.checkinDateFrom and self.checkinDateTo:
            subdomains = Domain.OR(
                [
                    [
                        (
                            "pms_checkin_partner_ids.arrival",
                            ">=",
                            self.checkinDateFrom,
                        ),
                        ("pms_checkin_partner_ids.arrival", "<=", self.checkinDateTo),
                    ],
                    [
                        (
                            "pms_checkin_partner_ids.departure",
                            ">=",
                            self.checkinDateFrom,
                        ),
                        (
                            "pms_checkin_partner_ids.departure",
                            "<=",
                            self.checkinDateTo,
                        ),
                    ],
                ]
            )
            domain = Domain.AND([domain, subdomains])
        return domain

    def to_odoo_context(self, env: api.Environment) -> dict:
        if self.pmsPropertyId:
            return {"pms_property_ids": [self.pmsPropertyId]}
        else:
            return {"pms_property_ids": env.user.pms_property_ids.ids}
