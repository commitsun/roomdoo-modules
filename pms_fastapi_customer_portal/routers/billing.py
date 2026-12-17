import unicodedata
from dataclasses import dataclass

from odoo import models

from odoo.addons.pms_fastapi.dependencies import PublicEnv
from odoo.addons.pms_fastapi.utils import ApiProblem
from odoo.addons.pms_fastapi_customer_portal.models.fastapi_endpoint import (
    customer_portal_router,
)
from odoo.addons.pms_fastapi_customer_portal.schemas.portal_billing import (
    PortalBilling,
    PortalBillingLock,
    PortalBillingRecipient,
    PortalFiscalDocumentType,
    PortalFiscalDocumentTypes,
)

from .checkin import CHECKIN_HELPER

BILLING_HELPER = "pms_fastapi_customer_portal.billing_router.helper"
FISCAL_DOCUMENT_TYPE_HELPER = (
    "pms_api_contact.contact_fiscal_document_type_router.helper"
)


@customer_portal_router.get("/portal/{token}/billing")
async def get_portal_billing(env: PublicEnv, token: str) -> PortalBilling:
    """Who the folio may be invoiced to, and the one the guest chose."""
    try:
        return env[BILLING_HELPER].new().get_billing(token)
    except ApiProblem as problem:
        return problem.response


@customer_portal_router.get("/portal/{token}/fiscal-document-types")
async def list_portal_fiscal_document_types(
    env: PublicEnv, token: str
) -> PortalFiscalDocumentTypes:
    """The fiscal document types of the staff ``/contact-fiscal-document``."""
    try:
        return env[BILLING_HELPER].new().get_fiscal_document_types(token)
    except ApiProblem as problem:
        return problem.response


@dataclass
class BillingPerson:
    """A person of the booking: its contacts, as holder, guest or client, and
    its check-ins. A line of the list has one person, with one name."""

    id: str
    name: str
    partners: models.Model
    guests: models.Model


class CustomerPortalBillingRouterHelper(models.AbstractModel):
    """Who the invoice of the folio of a portal token goes to.

    The guest chooses a person of the booking, or adds a company or person
    whose data it types. Whatever it types, no answer may tell whether a
    contact has a document: neither who is listed, nor with which name, nor
    whether it can be chosen.
    """

    _name = BILLING_HELPER
    _description = "Customer portal billing API router helper"

    # Scope

    def _get_folio(self, token):
        """The folio of the token, read with sudo, while it is confirmed.

        These are the folios whose check-in the portal serves: the billing
        form takes its countries and states from the check-in catalogs.
        """
        return self.env[CHECKIN_HELPER].new()._get_folio(token)

    # Read

    def get_billing(self, token) -> PortalBilling:
        folio = self._get_folio(token)
        if not self._is_available(folio):
            return PortalBilling.unavailable()
        recipients = self._get_recipients(folio)
        saved = folio.portal_invoice_recipient
        return PortalBilling(
            available=True,
            lock=self._get_lock(folio),
            recipients=recipients,
            recipientId=(
                saved if saved in [recipient.id for recipient in recipients] else None
            ),
        )

    def _is_available(self, folio):
        """A folio invoiced to its agency is not the guest's to invoice."""
        return not folio.invoice_to_agency

    def _get_lock(self, folio):
        """Why the billing data can no longer be changed, if it cannot: a
        guest has checked out, or a line other than a down payment has been
        invoiced."""
        if any(reservation.state == "done" for reservation in folio.reservation_ids):
            return PortalBillingLock.checkedOut
        if any(
            line.qty_invoiced > 0
            for line in folio.sale_line_ids
            if not line.display_type and not line.is_downpayment
        ):
            return PortalBillingLock.invoiced
        return None

    # Recipients

    def _get_recipients(self, folio):
        """The people of the booking, and then the companies and people added
        from the portal, with the name typed.

        A person that cannot be chosen is left out once someone has been
        added with its name: the guest added it to be able to choose it.
        """
        added = self._get_added_recipients(folio)
        added_names = {self._normalize_name(recipient.name) for recipient in added}
        people = [
            PortalBillingRecipient(
                id=person.id, name=person.name, selectable=self._is_selectable(person)
            )
            for person in self._get_people(folio)
        ]
        return [
            person
            for person in people
            if person.selectable or self._normalize_name(person.name) not in added_names
        ] + [
            PortalBillingRecipient(
                id=self._get_added_id(recipient), name=recipient.name, selectable=True
            )
            for recipient in added
        ]

    def _get_added_recipients(self, folio):
        return (
            self.env["pms.folio.portal.recipient"]
            .sudo()
            .search([("folio_id", "=", folio.id)])
        )

    @staticmethod
    def _get_added_id(recipient):
        return f"added:{recipient.id}"

    def _get_people(self, folio):
        """The holder, the guests with a name and the clients of the live
        reservations, but for the agencies.

        Whoever has the contact or the name of a person listed before is that
        same person: only names are shown, so two equal ones could not be told
        apart, and the holder is often a guest with a contact of its own.
        """
        stays = folio.reservation_ids.filtered(lambda stay: stay.state != "cancel")
        no_guests = self.env["pms.checkin.partner"].sudo()
        candidates = [
            BillingPerson(f"partner:{holder.id}", holder.name, holder, no_guests)
            for holder in folio.partner_id
        ]
        candidates += [
            BillingPerson(
                f"guest:{guest.id}",
                guest.partner_id._get_computed_name(
                    guest.lastname, guest.firstname, guest.lastname2
                ),
                guest.partner_id,
                guest,
            )
            for guest in stays.checkin_partner_ids.sorted("id")
        ]
        candidates += [
            BillingPerson(f"partner:{client.id}", client.name, client, no_guests)
            for client in stays.filtered(self._is_client_current).partner_id
        ]
        people = []
        for candidate in candidates:
            if not candidate.name or any(candidate.partners.mapped("is_agency")):
                continue
            person = self._find_person(people, candidate)
            if person:
                person.partners |= candidate.partners
                person.guests |= candidate.guests
            else:
                people.append(candidate)
        return people

    def _is_client_current(self, stay):
        """Whether the contact of the reservation is the one it names. When
        the holder of a folio is replaced, the PMS renames its reservations
        but leaves them the contact of the old holder."""
        return self._normalize_name(stay.partner_name) == self._normalize_name(
            stay.partner_id.name
        )

    def _find_person(self, people, candidate):
        name = self._normalize_name(candidate.name)
        return next(
            (
                person
                for person in people
                if person.partners & candidate.partners
                or self._normalize_name(person.name) == name
            ),
            None,
        )

    @staticmethod
    def _normalize_name(name):
        """The name without accents, case or extra spaces."""
        decomposed = unicodedata.normalize("NFKD", name or "")
        letters = "".join(
            char for char in decomposed if not unicodedata.combining(char)
        )
        return " ".join(letters.casefold().split())

    def _is_selectable(self, person):
        """Whether the person has a document to be invoiced with.

        A document given in the check-in counts by itself. It often is in the
        contact too, but not when another contact had it, and the list must
        not tell one case from the other.
        """
        return any(map(self._has_fiscal_document, person.partners)) or any(
            guest.portal_vat_document or guest._has_vat_document()
            for guest in person.guests
        )

    def _has_fiscal_document(self, partner):
        return self._has_fiscal_number(partner) or bool(
            self._get_vat_id_number(partner)
        )

    def _has_fiscal_number(self, partner):
        """Localizations add their own fiscal numbers."""
        return bool(partner.vat)

    def _get_vat_id_number(self, partner):
        """The first identity document of the contact whose category stands
        for the VAT (*Partner Field to map*), as a DNI or a NIE does in
        Spain."""
        return partner.id_numbers.filtered(
            lambda id_number: id_number.name
            and id_number.category_id.partner_map_field == "vat"
        ).sorted("id")[:1]

    # Fiscal document types

    def _get_fiscal_document_type_codes(self):
        """The fiscal document types of the staff API, which localizations
        extend."""
        return self.env[FISCAL_DOCUMENT_TYPE_HELPER].sudo().get_fiscal_document_types()

    def get_fiscal_document_types(self, token) -> PortalFiscalDocumentTypes:
        self._get_folio(token)
        return PortalFiscalDocumentTypes(
            items=[
                PortalFiscalDocumentType(code=code)
                for code in self._get_fiscal_document_type_codes()
            ]
        )
