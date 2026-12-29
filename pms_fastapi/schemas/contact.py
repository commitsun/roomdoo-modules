from datetime import date
from enum import Enum
from typing import Annotated

from fastapi import Query
from pydantic import AnyHttpUrl, Field

from odoo import api
from odoo.fields import Domain

from .base import BaseSearch, PmsBaseModel, SearchText, StrippedText
from .contact_id_number import ContactIdNumberId
from .contact_tag import ContactTagId
from .country import CountryId, CountrySummary
from .country_state import CountryStateId
from .payment_term import PaymentTermId
from .pms_sale_channel import SaleChannelId
from .pricelist import PricelistId


class ContactOrderField(str, Enum):
    name = "name"
    country = "country"
    email = "email"


CONTACT_ORDER_MAPPING = {
    "name": "complete_name",
    "country": "country_id",
    "email": "email",
}


class ContactGenderEnum(str, Enum):
    male = "male"
    female = "female"
    other = "other"


class ContactInvoicingPolicyEnum(str, Enum):
    property = "property"
    manual = "manual"
    checkout = "checkout"
    month_day = "month_day"


class ContactType(str, Enum):
    customer = "customer"
    supplier = "supplier"
    guest = "guest"
    agency = "agency"


class ContactTypeDetail(str, Enum):
    person = "person"
    company = "company"


class PhoneType(str, Enum):
    phone = "phone"
    mobile = "mobile"


class ContactFiscalDocumentType(PmsBaseModel):
    name: str


class Phone(PmsBaseModel):
    type: PhoneType
    number: str

    @classmethod
    def from_res_partner(cls, partner) -> list[dict]:
        res = []
        if partner.phone or partner.mobile:
            if partner.phone:
                res.append({"type": PhoneType.phone, "number": partner.phone})
            if partner.mobile:
                res.append({"type": PhoneType.mobile, "number": partner.mobile})
        return res


class ContactId(PmsBaseModel):
    id: int
    name: str | None = None

    @classmethod
    def parse_common_fields(cls, partner) -> dict:
        return {
            "id": partner.id,
            "name": partner.display_name,
        }

    @classmethod
    def from_res_partner(cls, partner):
        return cls(**cls.parse_common_fields(partner))

    @classmethod
    def from_res_partner_optional(cls, partner):
        """Serialize a partner, hiding the system 'various' simplified-invoice
        contact. Returns None when there's no partner or it's the 'various'
        contact, so simplified invoices/payments appear as having no contact.
        """
        if not partner:
            return None
        various = partner.env.ref("pms.various_pms_partner", raise_if_not_found=False)
        if various and partner.commercial_partner_id.id == various.id:
            return None
        return cls.from_res_partner(partner)


class ContactIdImage(ContactId):
    image: AnyHttpUrl | None = None

    @classmethod
    def from_res_partner(cls, partner):
        record_dict = cls.parse_common_fields(partner)
        if partner.image_128:
            image_url = cls.url_image_pms_api_rest(
                partner.env,
                "res.partner",
                partner.id,
                "image_128",
            )
            if image_url:
                record_dict["image"] = image_url
        return cls(**record_dict)


class ContactIdImageEmail(ContactIdImage):
    email: str = ""

    @classmethod
    def from_res_partner(cls, partner):
        record = super().from_res_partner(partner)
        record.email = partner.email or ""
        return record


class ContactBase(PmsBaseModel):
    id: int
    name: str
    phones: list[Phone]
    country: CountrySummary | None = None
    image: AnyHttpUrl | None = None

    @classmethod
    def parse_common_fields(cls, partner) -> dict:
        record_dict = {
            "id": partner.id,
            "name": partner.display_name,
            "country": CountrySummary.from_res_country(partner.country_id)
            if partner.country_id
            else None,
        }
        record_dict["phones"] = Phone.from_res_partner(partner)
        if partner.image_128:
            image_url = cls.url_image_pms_api_rest(
                partner.env,
                "res.partner",
                partner.id,
                "image_128",
            )
            if image_url:
                record_dict["image"] = image_url
        return record_dict


class ContactSummary(ContactBase):
    types: list[ContactType]
    email: str = ""

    @classmethod
    def from_res_partner(cls, partner):
        data = cls.parse_common_fields(partner)
        data["email"] = partner.email or ""
        partner_type = []
        if partner.is_agency:
            partner_type.append(ContactType.agency)
        if partner.pms_checkin_partner_ids:
            partner_type.append(ContactType.guest)
        if partner.customer_rank > 0:
            partner_type.append(ContactType.customer)
        if partner.supplier_rank > 0:
            partner_type.append(ContactType.supplier)
        data["types"] = partner_type
        return cls(**data)


class ContactDetail(PmsBaseModel):
    id: int
    contactType: ContactTypeDetail = ""
    is_agency: bool = Field(False, alias="isAgency")
    ref: str = Field("", alias="reference")
    name: str = Field(
        "",
        description="Contact name: the given name when the contact is a person, "
        "the company name when it is a company.",
    )
    lastname: str = Field(
        "",
        description="Last name. Only a person has last names; it is always "
        "empty for a company.",
    )
    email: str = Field("", alias="email")
    phones: list[Phone] = Field(default_factory=list)
    lang: str = Field("", alias="lang")
    nationality: CountryId | None = None
    gender: ContactGenderEnum | None = Field(None, alias="gender")
    birthdate_date: date | None = Field(None, alias="birthdate")
    street: str = Field("", alias="street")
    street2: str = Field("", alias="street2")
    zip: str = Field("", alias="zipCode")
    default_commission: float = Field(0.0, alias="defaultCommission")
    city: str = Field("", alias="city")
    state: CountryStateId | None = None
    country: CountryId | None = None
    paymentTerm: PaymentTermId | None = None
    invoicingPolicy: ContactInvoicingPolicyEnum | None = None
    pricelist: PricelistId | None = None
    tags: list[ContactTagId] = Field(default_factory=list)
    comment: str = Field("", alias="internalNotes")
    idNumbers: list[ContactIdNumberId] = Field(default_factory=list)
    fiscalIdNumber: str = ""
    fiscalIdNumberType: str = ""
    saleChannel: SaleChannelId | None = None

    @classmethod
    def _name_from_res_partner(cls, partner, is_company: bool) -> dict:
        """Public name fields of a contact, whatever its type.

        A company has a single name and no last names; a person has a given
        name and last names.
        """
        if is_company:
            return {"name": partner.name or "", "lastname": ""}
        return {
            "name": partner.firstname or "",
            "lastname": partner.lastname or "",
        }

    @classmethod
    def from_res_partner(cls, partner):
        filtered_data = cls._read_odoo_record(partner)
        is_company = partner.is_company
        # After the generic read: it fills name and lastname with the stored
        # values, which are not what the contract exposes.
        filtered_data.update(cls._name_from_res_partner(partner, is_company))
        filtered_data["contactType"] = (
            ContactTypeDetail.company if is_company else ContactTypeDetail.person
        )
        if partner.nationality_id:
            filtered_data["nationality"] = CountryId.from_res_country(
                partner.nationality_id
            )
        if partner.state_id:
            filtered_data["state"] = CountryStateId.from_res_country_state(
                partner.state_id
            )
        if partner.country_id:
            filtered_data["country"] = CountryId.from_res_country(partner.country_id)
        if partner.property_payment_term_id:
            filtered_data["paymentTerm"] = PaymentTermId.from_account_payment_term(
                partner.property_payment_term_id
            )
        if partner.property_product_pricelist:
            filtered_data["pricelist"] = PricelistId.from_product_pricelist(
                partner.property_product_pricelist
            )
        if partner.sale_channel_id:
            filtered_data["saleChannel"] = SaleChannelId.from_pms_sale_channel(
                partner.sale_channel_id
            )
        filtered_data["phones"] = Phone.from_res_partner(partner)
        filtered_data["tags"] = [
            ContactTagId.from_res_partner_category(tag) for tag in partner.category_id
        ]
        filtered_data["idNumbers"] = [
            ContactIdNumberId.from_res_partner_id_number(id_number)
            for id_number in partner.id_numbers
        ]
        if partner.vat:
            filtered_data["fiscalIdNumber"] = partner.vat
            filtered_data["fiscalIdNumberType"] = "vat"
        return cls(**filtered_data)


class ContactInsert(PmsBaseModel):
    contactType: ContactTypeDetail
    is_agency: bool = Field(False, alias="isAgency")
    ref: str = Field("", alias="reference")
    name: StrippedText = Field(
        "",
        description="Contact name: the given name when the contact is a person, "
        "the company name when it is a company.",
    )
    lastname: StrippedText = Field(
        "",
        description="Last name. Only accepted for a person; sending a value for "
        "a company is rejected.",
    )
    email: str = Field("", alias="email")
    phones: list[Phone] = Field(default_factory=list)
    lang: str = Field("", alias="lang")
    nationality_id: int | None = Field(None, alias="nationality")
    gender: ContactGenderEnum | None = Field(None, alias="gender")
    birthdate_date: date | None = Field(None, alias="birthdate")
    street: str = Field("", alias="street")
    street2: str = Field("", alias="street2")
    zip: str = Field("", alias="zipCode")
    city: str = Field("", alias="city")
    state_id: int | None = Field(None, alias="state")
    country_id: int | None = Field(None, alias="country")
    property_payment_term_id: int | None = Field(None, alias="paymentTerm")
    invoicing_policy: ContactInvoicingPolicyEnum | None = Field(
        None, alias="invoicingPolicy"
    )
    property_product_pricelist: int | None = Field(None, alias="pricelist")
    tags: list[int] = Field(default_factory=list)
    comment: str = Field("", alias="internalNotes")
    fiscalIdNumber: str = ""
    fiscalIdNumberType: str = ""
    default_commission: float = Field(0.0, alias="defaultCommission")
    sale_channel_id: int | None = Field(None, alias="saleChannel")

    @classmethod
    def surname_fields(cls) -> tuple:
        """Payload fields holding last names, which only apply to a person."""
        return ("lastname",)

    @classmethod
    def _name_input_fields(cls) -> set:
        """Payload fields holding the name, never written as they come."""
        return {"name"} | set(cls.surname_fields())

    def name_vals(self, is_company: bool, partner=None) -> dict:
        """Values to store the contact name, given the type it ends up with.

        A company keeps a single name: it is written as it comes and the
        distribution among the stored parts is left to Odoo, the same way its
        own form does. A person's name is their given name, and their last
        names are written as they come.

        ``partner`` is the contact being updated. It is needed to keep the
        current name when the payload changes the type without sending a new
        name: the name shown must not change on its own.
        """
        sent = self.model_fields_set
        switched = partner is not None and is_company != partner.is_company
        if is_company:
            if "name" in sent:
                return {"name": self.name}
            if switched:
                return {"name": partner.name}
            return {}
        vals = {}
        if "name" in sent:
            vals["firstname"] = self.name or False
        elif switched:
            vals["firstname"] = partner.name or False
        for field in self.surname_fields():
            if field in sent:
                vals[field] = getattr(self, field) or False
            elif switched:
                vals[field] = False
        return vals

    def to_res_partner(self, extra_exclude=None) -> dict:
        exclude_fields = {
            "phones",
            "contactType",
            "tags",
            "fiscalIdNumber",
            "fiscalIdNumberType",
        } | self._name_input_fields()
        if extra_exclude:
            exclude_fields = exclude_fields.union(extra_exclude)
        values = self.model_dump(exclude_unset=True)
        # The excluded fields are needed below, so they are dropped from the
        # values instead of being left out of the dump
        data = {
            name: value for name, value in values.items() if name not in exclude_fields
        }
        if values.get("tags"):
            data["category_id"] = [(6, 0, values.get("tags"))]
        contact_type = values.get("contactType")
        if contact_type in ["person", "company"]:
            # is_company, not company_type: company_type is not stored and its
            # value is not visible yet to the name inverse of the same write.
            data["is_company"] = contact_type == ContactTypeDetail.company
        for phone in values.get("phones", []):
            if phone["type"] == PhoneType.phone:
                data["phone"] = phone["number"]
            elif phone["type"] == PhoneType.mobile:
                data["mobile"] = phone["number"]
        return data


class ContactUpdate(ContactInsert):
    contactType: ContactTypeDetail = ""


class ContactSearch(BaseSearch):
    def __init__(
        self,
        globalSearch: Annotated[
            SearchText,
            Query(
                description="Search across name, email, phone and VAT fields"
                "this value (case-insensitive).",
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
        types: Annotated[
            list[ContactType] | None,
            Query(
                description="Filter contacts by type. Use repeated"
                " query parameters, e.g., ?types=customer&types=supplier"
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
        self.globalSearch = globalSearch
        self.name = name
        self.email = email
        self.contact_types = types
        self.countries = countries
        self.phone = phone

    def to_odoo_domain(self, env: api.Environment) -> Domain:
        domain = Domain.TRUE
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
        if self.name:
            domain &= Domain("complete_name", "ilike", self.name)
        if self.phone:
            domain &= Domain("phone_mobile_search", "ilike", self.phone)
        if self.email:
            domain &= Domain("email", "ilike", self.email)
        if self.contact_types:
            type_domains = []
            for contact_type in self.contact_types:
                if contact_type == ContactType.agency:
                    type_domains.append([("is_agency", "=", True)])
                elif contact_type == ContactType.customer:
                    type_domains.append([("customer_rank", ">", 0)])
                elif contact_type == ContactType.supplier:
                    type_domains.append([("supplier_rank", ">", 0)])
                elif contact_type == ContactType.guest:
                    type_domains.append([("pms_checkin_partner_ids", "!=", False)])
            if type_domains:
                domain = Domain.AND([domain, Domain.OR(type_domains)])
        if self.countries:
            subdomains = [[("country_id.name", "ilike", c)] for c in self.countries]
            domain = Domain.AND([domain, Domain.OR(subdomains)])
        return domain
