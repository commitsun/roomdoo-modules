import logging
import unicodedata
from dataclasses import dataclass

from fastapi.responses import Response

from odoo import _, models
from odoo.exceptions import ValidationError
from odoo.tools import escape_psql

from odoo.addons.pms_fastapi.dependencies import PublicEnv
from odoo.addons.pms_fastapi.utils import ApiProblem, build_problem
from odoo.addons.pms_fastapi_customer_portal.models.fastapi_endpoint import (
    customer_portal_router,
)
from odoo.addons.pms_fastapi_customer_portal.schemas.portal_billing import (
    PortalBilling,
    PortalBillingLock,
    PortalBillingRecipient,
    PortalBillingRecipientInput,
    PortalBillingUpdate,
    PortalFiscalDocumentType,
    PortalFiscalDocumentTypes,
)

from .checkin import CHECKIN_HELPER, MAX_CONTACT_TEXT_LENGTH, UNSAFE_LOOKUP_CHARS

_logger = logging.getLogger(__name__)

BILLING_HELPER = "pms_fastapi_customer_portal.billing_router.helper"
FISCAL_DOCUMENT_TYPE_HELPER = (
    "pms_api_contact.contact_fiscal_document_type_router.helper"
)
# Staff helper whose duplicate check finds the contact of a fiscal document.
CONTACT_LOOKUP_HELPER = "pms_api_contact.contact_id_number_router.helper"
VAT_TYPE = "vat"
# The contact lookup takes them as wildcards, or their escape, and no VAT has
# them.
VAT_WILDCARDS = ("%", "_", *UNSAFE_LOOKUP_CHARS)
# The text fields of the company or person to add, in the order their errors
# are answered, with the field of pms.folio.portal.recipient that keeps each
# one.
RECIPIENT_TEXT_FIELDS = {
    "name": "name",
    "fiscalDocumentType": "fiscal_document_type",
    "fiscalDocumentNumber": "fiscal_document_number",
    "street": "street",
    "zipCode": "zip",
    "city": "city",
}


@customer_portal_router.get("/portal/{token}/billing")
async def get_portal_billing(env: PublicEnv, token: str) -> PortalBilling:
    """Who the folio may be invoiced to, and the one the guest chose."""
    try:
        return env[BILLING_HELPER].new().get_billing(token)
    except ApiProblem as problem:
        return problem.response


@customer_portal_router.put(
    "/portal/{token}/billing", status_code=204, response_class=Response
)
async def update_portal_billing(
    env: PublicEnv, token: str, payload: PortalBillingUpdate
) -> Response:
    """Choose who the folio is invoiced to: someone listed, or a company or
    person to add."""
    try:
        env[BILLING_HELPER].new().update_billing(token, payload)
    except ApiProblem as problem:
        return problem.response
    return Response(status_code=204)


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
            lambda id_number: (
                id_number.name and id_number.category_id.partner_map_field == "vat"
            )
        ).sorted("id")[:1]

    # Update

    def update_billing(self, token, payload):
        """Save who the folio is invoiced to, and invoice it to them.

        The contact is resolved before anything is saved, so one that cannot
        be created saves nothing. The change is noted in the folio chatter.
        """
        folio = self._get_folio(token)
        self._check_editable(folio)
        if payload.recipientId is None:
            added = self._add_recipient(folio, payload.other)
            recipient_id, partner = self._get_added_id(added), added.partner_id
        else:
            recipient_id = payload.recipientId
            partner = self._resolve_listed(folio, recipient_id)
        folio.write(
            {
                "portal_invoice_recipient": recipient_id,
                "invoice_partner_id": partner.id,
            }
        )
        folio.message_post(
            body=_("Billing data changed from the customer portal"),
            subtype_xmlid="mail.mt_note",
        )

    def _check_editable(self, folio):
        if not self._is_available(folio):
            self._raise_problem(
                409,
                "/errors/billing-unavailable",
                _("Billing data not available"),
                _("This booking is invoiced to the agency it was booked with."),
            )
        lock = self._get_lock(folio)
        if lock:
            self._raise_problem(
                409,
                "/errors/billing-locked",
                _("Billing data locked"),
                _("The invoice of this booking is already in process."),
                lock=lock.value,
            )

    # Update: someone listed

    def _resolve_listed(self, folio, recipient_id):
        """The contact a line of the list is invoiced as."""
        selectable = {
            recipient.id: recipient.selectable
            for recipient in self._get_recipients(folio)
        }
        if recipient_id not in selectable:
            self._raise_invalid([self._field_error("recipientId", "unknownRecipient")])
        if not selectable[recipient_id]:
            self._raise_invalid(
                [self._field_error("recipientId", "recipientWithoutDocument")]
            )
        for added in self._get_added_recipients(folio):
            if self._get_added_id(added) == recipient_id:
                return added.partner_id
        (person,) = (
            person for person in self._get_people(folio) if person.id == recipient_id
        )
        return self._resolve_person(person)

    def _resolve_person(self, person):
        """The contact a person of the booking is invoiced as: the one it has
        with a document, or else the one that has the document of its
        check-in, which the portal does not link to the guest. It is used as
        it is and never shown.

        Without either, the person is invoiced without document. The guest is
        not told, as that depends on which documents the contacts have.
        """
        with_document = person.partners.filtered(self._has_fiscal_document)
        partner = (
            with_document[:1]
            or self._find_contact_of_guests(person.guests)
            or person.partners[:1]
            or self._find_invoice_contact(person)
            or self._create_guest_contact(person.guests[:1])
        )
        self._copy_document_to_vat(partner)
        return partner

    def _create_guest_contact(self, guest):
        """Make a contact, from its data and without document, for a guest the
        check-in left without one. The guest only notes it, so saving again
        uses it instead of making another: as its contact, it would keep the
        reception from linking the guest to the one that has its document."""
        partner = (
            self.env["res.partner"].sudo().create(guest._get_partner_create_vals())
        )
        guest.sudo().with_context(
            skip_set_partner_data=True
        ).portal_invoice_partner_id = partner
        return partner

    def _find_invoice_contact(self, person):
        """The contact made before to invoice the person, unless the guest has
        changed its name since."""
        return person.guests.portal_invoice_partner_id.filtered(
            lambda partner: (
                self._normalize_name(partner.name) == self._normalize_name(person.name)
            )
        )[:1]

    def _find_contact_of_guests(self, guests):
        """The contact that has the document of one of the guests: as an
        identity document, searched as the check-in does but without
        wildcards, as a guest may have typed them, or else as its VAT, which
        the check-in does not search."""
        id_numbers = self.env["res.partner.id_number"].sudo()
        for guest in guests.filtered(lambda guest: guest._has_vat_document()):
            number = guest.document_number
            id_number = id_numbers.search(
                [
                    ("name", "=ilike", escape_psql(number)),
                    ("category_id", "=", guest.document_type.id),
                ],
                limit=1,
            )
            if id_number:
                return id_number.partner_id
            if not any(wildcard in number for wildcard in VAT_WILDCARDS):
                contact = self._find_contact_by_document(
                    VAT_TYPE, number, guest.document_country_id
                )
                if contact:
                    return contact
        return self.env["res.partner"].sudo()

    def _copy_document_to_vat(self, partner):
        """Copy to the VAT of a contact without fiscal number the identity
        document that stands for it, as the staff ``set-fiscal-number`` does.

        The copy may fail, for instance when the number is not a valid VAT or
        another contact has it. The guest must not learn either, so a failed
        copy is left out and the contact is invoiced all the same.
        """
        id_number = self._get_vat_id_number(partner)
        if self._has_fiscal_number(partner) or not id_number:
            return
        try:
            with self.env.cr.savepoint():
                id_number.sudo().set_partner_id_field()
        except Exception as error:
            _logger.info(
                "Document of portal contact %s not copied to its VAT: %s",
                partner.id,
                error,
            )

    # Update: company or person to add

    def _add_recipient(self, folio, other):
        """Add the company or person typed, with the contact it is invoiced
        as. It replaces the one added before with the same name or document
        typed, which is how the guest corrects what it typed.

        Never by the contact: two documents typed find the same contact only
        when it already has both, and the list would tell.
        """
        values = self._get_recipient_values(other)
        partner = self._resolve_recipient(values)
        name = self._normalize_name(values["name"])
        document = self._get_document_key(
            values["fiscal_document_type"],
            values["fiscal_document_number"],
            self.env["res.country"].sudo().browse(values["country_id"]),
        )
        self._get_added_recipients(folio).filtered(
            lambda added: (
                self._normalize_name(added.name) == name
                or self._get_document_key(
                    added.fiscal_document_type,
                    added.fiscal_document_number,
                    added.country_id,
                )
                == document
            )
        ).unlink()
        return (
            self.env["pms.folio.portal.recipient"]
            .sudo()
            .create(dict(values, folio_id=folio.id, partner_id=partner.id))
        )

    @staticmethod
    def _get_document_key(document_type, number, country):
        """The fiscal document typed, without case, spaces or separators, nor
        the code of the country typed before a VAT."""
        number = "".join(char for char in number if char.isalnum()).upper()
        code = (country.code or "").upper()
        if document_type == VAT_TYPE and code and number.startswith(code):
            number = number[len(code) :]
        return document_type, number

    def _get_recipient_values(self, other):
        """The company or person typed, trimmed, as values of
        pms.folio.portal.recipient, or a 422 with every field error.

        An unknown fiscal document type or country counts as a missing one.
        A text too long is refused before any contact is looked up, as only a
        new contact would fail with it.
        The fiscal document is only checked once its type, number and country
        are valid.
        """
        other = other or PortalBillingRecipientInput()
        document_types = self._get_fiscal_document_type_codes()
        values = {}
        errors = []
        for api_field, field in RECIPIENT_TEXT_FIELDS.items():
            values[field] = (getattr(other, api_field) or "").strip()
            if not values[field] or (
                field == "fiscal_document_type" and values[field] not in document_types
            ):
                errors.append(self._field_error(api_field, "required"))
            elif len(values[field]) > MAX_CONTACT_TEXT_LENGTH:
                errors.append(self._field_error(api_field, "tooLong"))
        country = self.env["res.country"].sudo().browse(other.countryId or [])
        country = country.exists()
        if not country:
            errors.append(self._field_error("countryId", "required"))
        else:
            state_error = self._get_state_error(country, other.stateId)
            if state_error:
                errors.append(self._field_error("stateId", state_error))
            if not errors:
                errors.extend(
                    self._get_fiscal_document_errors(
                        values["fiscal_document_type"],
                        values["fiscal_document_number"],
                        country,
                    )
                )
        if errors:
            self._raise_invalid(errors)
        values.update(country_id=country.id, state_id=other.stateId or False)
        return values

    def _get_state_error(self, country, state_id):
        """A country with states needs one of them, and others none."""
        if not state_id:
            return "required" if country.state_ids else None
        if state_id not in country.state_ids.ids:
            return "invalidState"
        return None

    def _get_fiscal_document_errors(self, document_type, number, country):
        """The errors of a fiscal document, checked before any contact is
        looked up or created. Localizations add their own rules.

        A VAT must pass the check base_vat runs on the contacts, with the
        country typed: a VAT that starts with the code of a country is
        checked against that country, else against the country typed.
        """
        if document_type != VAT_TYPE:
            return []
        partners = self.env["res.partner"].sudo()
        if (
            any(wildcard in number for wildcard in VAT_WILDCARDS)
            or partners._run_vat_test(number, country, True) is False
        ):
            return [self._field_error("fiscalDocumentNumber", "invalidVat")]
        return []

    def _resolve_recipient(self, values):
        """The contact the company or person typed is invoiced as.

        The contact that already has the fiscal document is used as it is,
        never changed nor read back, and the guest is answered alike whether
        it exists or not. Else a new contact is created."""
        country = self.env["res.country"].sudo().browse(values["country_id"])
        contact = self._find_contact_by_document(
            values["fiscal_document_type"], values["fiscal_document_number"], country
        )
        return contact or self._create_recipient_contact(values)

    def _find_contact_by_document(self, document_type, number, country):
        """The contact that has the fiscal document, as the staff duplicate
        check finds it, which localizations extend. Each stored form of the
        number is looked up, in turn, and then a VAT as the VAT uniqueness
        would find it."""
        lookup = self.env[CONTACT_LOOKUP_HELPER].new()
        stored_numbers = self._get_stored_numbers(document_type, number, country)
        for stored_number in stored_numbers:
            contacts = lookup.get_duplicate_fiscal_number(
                stored_number, document_type, country.id
            )
            if contacts:
                return contacts.sudo()[:1]
        if document_type == VAT_TYPE:
            return self._find_vat_in_country(stored_numbers[0], country)
        return self.env["res.partner"].sudo()

    def _find_vat_in_country(self, stored_number, country):
        """The contact the VAT uniqueness finds for a new contact of the
        country typed, which the duplicate check misses: the uniqueness takes
        a VAT with the code of another country as the number without it in
        the country of the contact, and the duplicate check in the country
        of the code. A new contact would be refused only when it exists."""
        partners = self.env["res.partner"].sudo()
        if not country:
            return partners
        return partners.search(
            [
                (
                    "vat",
                    "=ilike",
                    partners._get_vat_without_country(stored_number, country),
                ),
                ("country_id", "=", country.id),
            ],
            limit=1,
        )

    def _get_stored_numbers(self, document_type, number, country):
        """The forms a contact may store the fiscal document number in.

        base_vat compacts a VAT that starts with the code of the contact's
        country, so a new contact would store it that way and the VAT
        uniqueness compares that form: looking up the number as typed would
        miss the contact that has it, and the new one would be refused. A
        number typed without the country code is also looked up with it,
        compacted, as base_vat stores it when typed with the code.
        """
        if document_type != VAT_TYPE:
            return [number]
        partners = self.env["res.partner"].sudo()
        stored = partners._fix_vat_number(number, country.id)
        with_code = partners._fix_vat_number(
            partners._get_vat_with_country(number, country), country.id
        )
        return list(dict.fromkeys((stored, with_code)))

    def _prepare_recipient_contact_values(self, values):
        """A company for a VAT, a person for any other document."""
        return {
            "name": values["name"],
            "is_company": values["fiscal_document_type"] == VAT_TYPE,
            "street": values["street"],
            "zip": values["zip"],
            "city": values["city"],
            "country_id": values["country_id"],
            "state_id": values["state_id"],
        }

    def _create_recipient_contact(self, values):
        """A new contact with the data typed. Its fiscal document is set as
        the staff contacts set it, which localizations extend.

        A constraint the lookup did not foresee may still reject the contact.
        Its message could tell the guest about another contact, so nothing is
        saved and the number is answered as not valid.
        """
        try:
            with self.env.cr.savepoint():
                contact = (
                    self.env["res.partner"]
                    .sudo()
                    .create(self._prepare_recipient_contact_values(values))
                )
                contact.set_fiscal_document_data(
                    values["fiscal_document_number"], values["fiscal_document_type"]
                )
        except ValidationError as error:
            _logger.info("Portal billing contact not created: %s", error)
            self._raise_invalid(
                [self._field_error("fiscalDocumentNumber", "invalidVat")]
            )
        return contact

    # Problems

    def _raise_problem(self, status, type_, title, detail, **extra):
        raise ApiProblem(build_problem(status, type_, title, detail, **extra))

    def _raise_invalid(self, errors):
        """Answer 422 with the field errors, which never tell whether a
        contact has the fiscal document typed."""
        self._raise_problem(
            422,
            "/errors/billing-invalid",
            _("Invalid billing data"),
            _("Some billing data is missing or not valid."),
            errors=errors,
        )

    @staticmethod
    def _field_error(field, code):
        return {"field": field, "code": code}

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
