from fastapi import HTTPException, Response, status

from odoo import _, models

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv
from odoo.addons.pms_fastapi.models.fastapi_endpoint import pms_api_router
from odoo.addons.pms_fastapi.schemas.contact import ContactId
from odoo.addons.pms_fastapi.schemas.contact_id_number import (
    ContactIdNumberCategorySummary,
    ContactIdNumberInsert,
    ContactIdNumberSummary,
    ContactIdNumberUpdate,
)

# Characters that a LIKE pattern takes for wildcards or escapes: no document
# number holds them.
LIKE_SPECIAL_CHARACTERS = ("%", "_", "\\")


@pms_api_router.get(
    "/contacts/duplicate/id-numbers",
    response_model=ContactId,
    responses={
        204: {"description": "No duplicate identification number found"},
    },
    tags=["utilities"],
)
async def get_duplicate_id_numbers(
    env: AuthenticatedEnv,
    category: int,
    number: str,
    country: int,
) -> ContactId | Response:
    """
    Get duplicate contact by identification number. Should be called before
    creating or updating a contact id number.
    """
    helper = env["pms_api_contact.contact_id_number_router.helper"].new()
    if not helper._is_whole_number(number):
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    duplicate_partner = helper._within_user_companies(
        env["res.partner.id_number"]
        .sudo()
        .get_duplicate(
            number,
            env["res.partner.id_category"].sudo().browse(category),
            env["res.country"].sudo().browse(country),
        )
    )
    if duplicate_partner:
        return ContactId.from_res_partner(duplicate_partner[:1])
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@pms_api_router.get(
    "/contacts/duplicate/fiscal-number",
    response_model=ContactId,
    responses={
        204: {"description": "No duplicate fiscal number found"},
    },
    tags=["utilities"],
)
async def get_duplicate_fiscal_number(
    env: AuthenticatedEnv,
    type: str,
    number: str,
    country: int | None = None,
) -> ContactId | Response:
    """
    Get duplicate contact by fiscal number. Should be called before
    creating or updating a contact fiscal number.
    """
    helper = env["pms_api_contact.contact_id_number_router.helper"].new()
    if not helper._is_whole_number(number):
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    duplicate_partner = helper._within_user_companies(
        helper.get_duplicate_fiscal_number(number, type, country)
    )
    if duplicate_partner:
        return ContactId.from_res_partner(duplicate_partner[:1])
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@pms_api_router.get(
    "/id-number-categories",
    response_model=list[ContactIdNumberCategorySummary],
    tags=["contact_id_number"],
)
async def list_id_number_categories(
    env: AuthenticatedEnv,
    country: int | None = None,
) -> list[ContactIdNumberCategorySummary]:
    category_search_domain = []
    if country:
        category_search_domain = [
            "|",
            ("country_ids", "=", False),
            ("country_ids", "in", [country]),
        ]
    categories = env["res.partner.id_category"].sudo().search(category_search_domain)
    return [
        ContactIdNumberCategorySummary.from_res_partner_id_number_category(category)
        for category in categories
    ]


@pms_api_router.get(
    "/contacts/{contact_id}/id-numbers",
    response_model=list[ContactIdNumberSummary],
    tags=["contact_id_number"],
)
async def contact_id_numbers(
    env: AuthenticatedEnv,
    contact_id: int,
) -> list[ContactIdNumberSummary]:
    """Get identification numbers of a contact"""
    helper = env["pms_api_contact.contact_id_number_router.helper"].new()
    partner = helper._get_partner_or_404(contact_id)
    reveal = env["pms.api.contact.reveal"]
    shown = reveal.reveal(partner)
    id_numbers = []
    for id_number in partner.id_numbers:
        summary = ContactIdNumberSummary.from_res_partner_id_number(id_number)
        if not shown:
            reveal.mask_response(summary, name="mask_number")
        id_numbers.append(summary)
    return id_numbers


@pms_api_router.post(
    "/contacts/{contact_id}/id-numbers",
    response_model=ContactIdNumberSummary,
    status_code=201,
    tags=["contact_id_number"],
)
async def create_contact_id_number(
    env: AuthenticatedEnv,
    contact_id: int,
    idNumberData: ContactIdNumberInsert,
) -> ContactIdNumberSummary:
    helper = env["pms_api_contact.contact_id_number_router.helper"].new()
    helper._get_partner_or_404(contact_id)
    new_id_number = helper.create_id_number(contact_id, idNumberData)
    return ContactIdNumberSummary.from_res_partner_id_number(new_id_number)


@pms_api_router.patch(
    "/contacts/{contact_id}/id-numbers/{idNumber_id}",
    response_model=ContactIdNumberSummary,
    tags=["contact_id_number"],
)
async def update_contact_id_number(
    env: AuthenticatedEnv,
    contact_id: int,
    idNumber_id: int,
    idNumberData: ContactIdNumberUpdate,
) -> ContactIdNumberSummary:
    helper = env["pms_api_contact.contact_id_number_router.helper"].new()
    id_number = helper._get_id_number_for_contact(contact_id, idNumber_id)
    helper.write_id_number(id_number, idNumberData)
    return env["pms.api.contact.reveal"].shown(
        ContactIdNumberSummary.from_res_partner_id_number(id_number),
        id_number.partner_id,
        name="mask_number",
    )


@pms_api_router.put(
    "/contacts/{contact_id}/id-numbers/{idNumber_id}/set-fiscal-number",
    response_model=ContactIdNumberSummary,
    tags=["contact_id_number"],
)
async def set_fiscal_number_contact_id_number(
    env: AuthenticatedEnv,
    contact_id: int,
    idNumber_id: int,
) -> ContactIdNumberSummary:
    helper = env["pms_api_contact.contact_id_number_router.helper"].new()
    id_number = helper._get_id_number_for_contact(contact_id, idNumber_id)
    id_number.sudo().set_partner_id_field()
    return env["pms.api.contact.reveal"].shown(
        ContactIdNumberSummary.from_res_partner_id_number(id_number),
        id_number.partner_id,
        name="mask_number",
    )


@pms_api_router.delete(
    "/contacts/{contact_id}/id-numbers/{idNumber_id}",
    status_code=204,
    tags=["contact_id_number"],
)
async def delete_contact_id_number(
    env: AuthenticatedEnv,
    contact_id: int,
    idNumber_id: int,
):
    helper = env["pms_api_contact.contact_id_number_router.helper"].new()
    id_number = helper._get_id_number_for_contact(contact_id, idNumber_id)
    id_number.sudo().unlink()


class PmsApiContactIdNumberRouterHelper(models.AbstractModel):
    _name = "pms_api_contact.contact_id_number_router.helper"
    _description = "Pms api contact  id number Service Helper"

    @staticmethod
    def _is_whole_number(number: str) -> bool:
        """Whether ``number`` can only match itself: the duplicate checks
        compare with LIKE operators, where a wildcard would bring up the
        holders of other numbers."""
        return bool(number) and not any(
            character in number for character in LIKE_SPECIAL_CHARACTERS
        )

    def _within_user_companies(self, partners):
        """The given contacts that the user may reach, with the rule of
        /contacts/{id}: those without a company, shared by the whole
        instance, and those of the user's companies."""
        if not partners:
            return self.env["res.partner"]
        return partners.filtered_domain(
            self.env["pms_api_contact.contact_router.helper"]._get_multicompany_rule()
        )

    def _get_partner_or_404(self, contact_id: int):
        partner = self._within_user_companies(
            self.env["res.partner"].sudo().search([("id", "=", contact_id)])
        )
        if not partner:
            raise HTTPException(
                status_code=404,
                detail=_("contact not found"),
            )
        return partner

    def _get_id_number_for_contact(self, contact_id: int, id_number_id: int):
        self._get_partner_or_404(contact_id)
        id_number = self.env["res.partner.id_number"].sudo().browse(id_number_id)
        if id_number.partner_id.id != contact_id:
            raise HTTPException(
                status_code=400,
                detail=_("The id number %s does not belong to the contact %s")
                % (id_number_id, contact_id),
            )
        return id_number

    def get_duplicate_fiscal_number(
        self, fiscal_number: str, document_type: str, country_id: int | None = None
    ):
        if document_type == "vat":
            country = self.env["res.country"].browse(country_id) if country_id else None
            return (
                self.env["res.partner"].sudo().get_duplicate_vat(fiscal_number, country)
            )

    def _prepare_create_id_number_vals(
        self,
        contact_id: int,
        data: ContactIdNumberInsert,
    ):
        return self._map_support_number(data.to_res_partner_id_number(contact_id))

    def _prepare_update_id_number_vals(
        self,
        data: ContactIdNumberUpdate,
    ):
        return self._map_support_number(data.to_res_partner_id_number())

    def _map_support_number(self, vals):
        if "support_number" in vals:
            vals.update(
                self.env["res.partner.id_number"]._get_api_support_number_vals(
                    vals.pop("support_number")
                )
            )
        return vals

    def _without_kept_hint(self, vals, id_number=None):
        """The values to write without the document number when it comes back
        as the hint that a masked response gave of the stored one, which
        stays. Any other hint is refused: a hint is never stored."""
        limits = self.env["pms.api.listing.limits"]
        stored = id_number.name if id_number else False
        if "name" in vals and limits.kept_hint(
            vals["name"], stored, limits.mask_number
        ):
            del vals["name"]
        return vals

    def create_id_number(self, contact_id: int, data: ContactIdNumberInsert):
        vals = self._without_kept_hint(
            self._prepare_create_id_number_vals(contact_id, data)
        )
        return self.env["res.partner.id_number"].sudo().create(vals)

    def write_id_number(self, idNumber, data: ContactIdNumberUpdate):
        vals = self._without_kept_hint(
            self._prepare_update_id_number_vals(data), idNumber
        )
        idNumber.write(vals)
