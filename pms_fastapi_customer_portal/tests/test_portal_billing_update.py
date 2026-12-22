from unittest.mock import patch

from fastapi import status

from odoo.exceptions import ValidationError

from .common import CommonTestPortalBilling

CHATTER_MESSAGE = "Billing data changed from the customer portal"
OTHER_FIELDS = (
    "name",
    "fiscalDocumentType",
    "fiscalDocumentNumber",
    "street",
    "zipCode",
    "city",
    "countryId",
)


class TestPortalBillingUpdate(CommonTestPortalBilling):
    def setUp(self):
        super().setUp()
        self.parking = self.env["product.product"].create(
            {"name": "Parking", "list_price": 13.0, "per_day": False}
        )
        self.env["pms.service"].create(
            {
                "reservation_id": self.folio.reservation_ids.id,
                "product_id": self.parking.id,
            }
        )
        # Portugal has states and France none.
        self.pt_state = self.env["res.country.state"].search(
            [("country_id", "=", self.portugal.id)], limit=1
        )
        self.france = self.env.ref("base.fr")

    def _put_billing(self, payload, folio=None):
        return self._request("PUT", self._billing_url(folio), json=payload)

    def _choose(self, name, folio=None):
        """Choose the line listed with the name."""
        return self._put_billing(
            {"recipientId": self._recipient_id(name, folio)}, folio
        )

    def _added(self, folio=None):
        """The companies and people added to the folio."""
        return self.env["pms.folio.portal.recipient"].search(
            [("folio_id", "=", (folio or self.folio).id)]
        )

    def _other_input(self, **values):
        """The data of a Portuguese company the guest may type."""
        data = {
            "name": "Asociados Lda",
            "fiscalDocumentType": "vat",
            "fiscalDocumentNumber": "PT501964843",
            "street": "Avenida da Liberdade 1",
            "zipCode": "1250-096",
            "city": "Lisboa",
            "countryId": self.portugal.id,
            "stateId": self.pt_state.id,
        }
        data.update(values)
        return data

    def _french_input(self, **values):
        data = self._other_input(
            name="Société",
            fiscalDocumentNumber="FR40303265045",
            countryId=self.france.id,
            stateId=None,
        )
        data.update(values)
        return data

    def _invoiced_to(self, folio=None):
        """The invoice contacts of the nights, services and sale lines."""
        folio = folio or self.folio
        nights = folio.reservation_ids.reservation_line_ids
        sale_lines = folio.sale_line_ids.filtered(
            lambda line: not line.display_type and not line.is_downpayment
        )
        return (
            nights.mapped("default_invoice_to")
            | folio.service_ids.mapped("default_invoice_to")
            | sale_lines.mapped("default_invoice_to")
        )

    def _portal_messages(self, folio=None):
        return (folio or self.folio).message_ids.filtered(
            lambda message: CHATTER_MESSAGE in (message.body or "")
        )

    def _assert_saved(self, response):
        self.assertEqual(
            response.status_code, status.HTTP_204_NO_CONTENT, response.text
        )
        self.assertEqual(response.content, b"")

    def _assert_invalid(self, response, errors):
        body = self._assert_problem(
            response, status.HTTP_422_UNPROCESSABLE_ENTITY, "/errors/billing-invalid"
        )
        self.assertEqual(body["errors"], errors)
        return body

    def _assert_nothing_saved(self, folio=None):
        folio = folio or self.folio
        self.assertFalse(self._added(folio))
        self.assertFalse(folio.portal_invoice_recipient)
        self.assertFalse(folio.invoice_partner_id)
        self.assertFalse(self._invoiced_to(folio))
        self.assertFalse(self._portal_messages(folio))

    def _set_holder(self, **values):
        holder = self._create_person(
            "Ana", "Silva", **dict({"country_id": self.portugal.id}, **values)
        )
        self.folio.partner_id = holder
        return holder

    # A person of the booking

    def test_holder_is_invoiced(self):
        holder = self._set_holder(vat="PT501964843")

        self._assert_saved(self._choose("Ana Silva"))

        self.assertEqual(self.folio.invoice_partner_id, holder)
        self.assertEqual(self._invoiced_to(), holder)
        self.assertIn(holder, self.folio.partner_invoice_ids)
        self.assertEqual(holder.vat, "PT501964843")
        self.assertFalse(self._added())
        message = self._portal_messages()
        self.assertEqual(len(message), 1)
        self.assertEqual(message.subtype_id, self.env.ref("mail.mt_note"))
        self.assertEqual(
            self._get_billing().json()["recipientId"], f"partner:{holder.id}"
        )

    def test_identity_document_is_copied_to_the_vat(self):
        holder = self._set_holder(
            id_numbers=self._id_number(self.tax_card, "501964843")
        )

        self._assert_saved(self._choose("Ana Silva"))

        self.assertEqual(holder.vat, "501964843")
        self.assertEqual(self.folio.invoice_partner_id, holder)
        self.assertEqual(self._invoiced_to(), holder)

    def test_person_is_invoiced_when_its_document_cannot_be_copied(self):
        """A copy the VAT checks reject is left out, unseen by the guest."""
        holder = self._set_holder(id_numbers=self._id_number(self.tax_card, "999"))

        self._assert_saved(self._choose("Ana Silva"))

        self.assertFalse(holder.vat)
        self.assertEqual(self.folio.invoice_partner_id, holder)
        self.assertEqual(self._invoiced_to(), holder)
        self.assertEqual(len(self._portal_messages()), 1)

    def test_guest_is_invoiced_as_the_contact_of_its_check_in(self):
        self._check_in(self.guest, "Ann", "Lee", "501964843")

        self._assert_saved(self._choose("Ann Lee"))

        self.assertTrue(self.guest.partner_id)
        self.assertEqual(self.folio.invoice_partner_id, self.guest.partner_id)
        self.assertEqual(self._invoiced_to(), self.guest.partner_id)
        # As stored for a contact without country.
        self.assertEqual(self.guest.partner_id.vat, "PT501964843")
        self.assertEqual(
            self._get_billing().json()["recipientId"], f"guest:{self.guest.id}"
        )

    def test_holder_is_invoiced_as_the_guest_with_its_name(self):
        """The holder has no document, and its check-in has made a contact
        with it."""
        self._set_holder()
        self._check_in(self.guest, "Ana", "Silva", "501964843")

        self._assert_saved(self._choose("Ana Silva"))

        self.assertEqual(self.folio.invoice_partner_id, self.guest.partner_id)

    def test_guest_is_invoiced_as_the_contact_that_has_its_document(self):
        """The check-in leaves such a guest without contact. It stays so, the
        contact is not shown and the answer is the one of a new document."""
        existing = self._create_person(
            "Mallory",
            "Stranger",
            country_id=self.portugal.id,
            id_numbers=self._id_number(self.tax_card, "501964843"),
        )
        self._check_in(self.guest, "Ann", "Lee", "501964843")
        self.assertFalse(self.guest.partner_id)

        response = self._choose("Ann Lee")

        self._assert_saved(response)
        self.assertEqual(self.folio.invoice_partner_id, existing)
        self.assertEqual(existing.vat, "501964843")
        self.assertEqual(existing.name, "Mallory Stranger")
        self.assertFalse(self.guest.partner_id)
        self.assertNotIn("Mallory", self._get_billing().text)

    def test_guest_document_with_wildcards_finds_no_contact(self):
        """The search of the check-in takes ``%`` and ``_`` as wildcards, so
        it leaves the guest without contact."""
        existing = self._create_person(
            "Mallory", "Stranger", id_numbers=self._id_number(self.tax_card, "HELD1")
        )
        for guest, firstname, number in (
            (self.guest, "Ann", "%"),
            (self.other_guest, "Bob", "HELD_"),
        ):
            with self.subTest(number=number):
                self._check_in(guest, firstname, "Lee", number)
                self.assertFalse(guest.partner_id)

                self._assert_saved(self._choose(f"{firstname} Lee"))

                self.assertNotEqual(self.folio.invoice_partner_id, existing)
                self.assertEqual(self.folio.invoice_partner_id.name, f"{firstname} Lee")

    def test_guest_is_saved_alike_after_replacing_its_document(self):
        """Once it has given the document it can be chosen, whether a contact
        keeps it or not."""
        self._create_person(
            "Mallory", "Stranger", id_numbers=self._id_number(self.tax_card, "HELD1")
        )
        self._create_person(
            "Trent", "Stranger", id_numbers=self._id_number(self.travel_card, "HELD2")
        )
        for guest, firstname, number, replacement in (
            (self.guest, "Ann", "FREE1", "FREE2"),
            (self.other_guest, "Bob", "HELD1", "HELD2"),
        ):
            with self.subTest(number=number):
                self._check_in(guest, firstname, "Lee", number)
                self._check_in(guest, firstname, "Lee", replacement, self.travel_card)

                self._assert_saved(self._choose(f"{firstname} Lee"))

                self.assertEqual(self.folio.invoice_partner_id.name, f"{firstname} Lee")

    def _check_in_without_contact(self):
        """Check in a guest whose documents other contacts have, which the
        portal leaves without contact. Returns those contacts."""
        mallory = self._create_person(
            "Mallory", "Stranger", id_numbers=self._id_number(self.tax_card, "HELD1")
        )
        trent = self._create_person(
            "Trent", "Stranger", id_numbers=self._id_number(self.travel_card, "HELD2")
        )
        self._check_in(self.guest, "Ann", "Lee", "HELD1")
        self._check_in(self.guest, "Ann", "Lee", "HELD2", self.travel_card)
        self.assertFalse(self.guest.partner_id)
        return mallory, trent

    def test_guest_without_contact_is_invoiced_as_the_same_one_every_time(self):
        """The contact made for its invoice is used again when saving again,
        and the guest is still left without contact for the reception."""
        mallory, trent = self._check_in_without_contact()

        for _save in range(3):
            self._assert_saved(self._choose("Ann Lee"))

        contact = self.folio.invoice_partner_id
        self.assertFalse(self.guest.partner_id)
        self.assertEqual(self._invoiced_to(), contact)
        self.assertEqual(
            self.env["res.partner"].search([("name", "=", "Ann Lee")]), contact
        )
        self.assertFalse(contact.id_numbers)
        self.assertFalse(contact.vat)
        # The guest keeps the document it gave, and the other contacts theirs.
        self.assertEqual(self.guest.document_number, "HELD2")
        self.assertEqual(self.guest.document_type, self.travel_card)
        self.assertEqual(mallory.id_numbers.name, "HELD1")
        self.assertEqual(trent.id_numbers.name, "HELD2")
        self.assertEqual(
            self._get_billing().json()["recipientId"], f"guest:{self.guest.id}"
        )

    def test_reception_links_a_guest_already_invoiced(self):
        """The reception types the document of the guest and links it to the
        contact that has it, as if it had not been invoiced from the portal."""
        mallory, _trent = self._check_in_without_contact()
        self._assert_saved(self._choose("Ann Lee"))

        self.guest.write(
            {"document_type": self.tax_card.id, "document_number": "HELD1"}
        )

        self.assertEqual(self.guest.partner_id, mallory)
        self._assert_saved(self._put_billing({"recipientId": f"guest:{self.guest.id}"}))
        self.assertEqual(self.folio.invoice_partner_id, mallory)

    def test_guest_renamed_is_not_invoiced_with_its_old_name(self):
        self._check_in_without_contact()
        self._assert_saved(self._choose("Ann Lee"))
        self._patch_guest(self.guest, firstname="Eve")

        self._assert_saved(self._choose("Eve Lee"))

        self.assertEqual(self.folio.invoice_partner_id.name, "Eve Lee")

    def test_guest_is_invoiced_as_the_contact_with_its_document_as_vat(self):
        """A contact may have the document of a guest only as its VAT. The
        check-in then gives the guest a contact without it."""
        self.default_fastapi_odoo_env = self.env(
            context=dict(self.env.context, test_vat=True)
        )
        existing = self._create_person(
            "Mallory", "Stranger", country_id=self.portugal.id, vat="PT501964843"
        )
        self._check_in(self.guest, "Ann", "Lee", "501964843")
        self.assertFalse(self.guest.partner_id.id_numbers)

        self._assert_saved(self._choose("Ann Lee"))

        self.assertEqual(self.folio.invoice_partner_id, existing)
        self.assertEqual(self._invoiced_to(), existing)
        self.assertEqual(existing.name, "Mallory Stranger")
        self.assertNotIn("Mallory", self._get_billing().text)

    def test_person_without_document_cannot_be_chosen(self):
        self._set_holder()

        response = self._choose("Ana Silva")

        self._assert_invalid(
            response, [{"field": "recipientId", "code": "recipientWithoutDocument"}]
        )
        self._assert_nothing_saved()

    def test_only_the_lines_of_the_folio_can_be_chosen(self):
        self._set_holder(vat="PT501964843")
        stranger = self._create_person("Mallory", "Stranger", vat="FR40303265045")
        other_folio = self._create_folio([(self.single, 3, 1, 1, 0)])
        added = self._add_recipient("Elsewhere Lda", stranger, other_folio)
        for recipient_id in (
            f"partner:{stranger.id}",
            f"guest:{other_folio.checkin_partner_ids.id}",
            f"added:{added.id}",
            "holder",
            "",
        ):
            with self.subTest(recipient_id=recipient_id):
                response = self._put_billing({"recipientId": recipient_id})

                self._assert_invalid(
                    response, [{"field": "recipientId", "code": "unknownRecipient"}]
                )
                self._assert_nothing_saved()

    def test_a_line_and_the_data_of_another_are_not_accepted(self):
        holder = self._set_holder(vat="PT501964843")

        response = self._put_billing(
            {"recipientId": f"partner:{holder.id}", "other": self._other_input()}
        )

        self.assertEqual(response.status_code, 422, response.text)
        self._assert_nothing_saved()

    # Company or person

    def test_company_is_created_and_invoiced(self):
        partners_before = self.env["res.partner"].search([])

        self._assert_saved(self._put_billing({"other": self._other_input()}))

        contact = self.folio.invoice_partner_id
        self.assertNotIn(contact, partners_before)
        self.assertEqual(
            (
                contact.is_company,
                contact.name,
                contact.vat,
                contact.street,
                contact.zip,
                contact.city,
                contact.country_id,
                contact.state_id,
            ),
            (
                True,
                "Asociados Lda",
                "PT501964843",
                "Avenida da Liberdade 1",
                "1250-096",
                "Lisboa",
                self.portugal,
                self.pt_state,
            ),
        )
        self.assertEqual(self._invoiced_to(), contact)
        self.assertIn(contact, self.folio.partner_invoice_ids)
        added = self._added()
        self.assertEqual(
            (
                added.partner_id,
                added.name,
                added.fiscal_document_type,
                added.fiscal_document_number,
                added.street,
                added.zip,
                added.city,
                added.country_id,
                added.state_id,
            ),
            (
                contact,
                "Asociados Lda",
                "vat",
                "PT501964843",
                "Avenida da Liberdade 1",
                "1250-096",
                "Lisboa",
                self.portugal,
                self.pt_state,
            ),
        )
        body = self._get_billing().json()
        self.assertEqual(
            body["recipients"][-1],
            {"id": f"added:{added.id}", "name": "Asociados Lda", "selectable": True},
        )
        self.assertEqual(body["recipientId"], f"added:{added.id}")
        self.assertEqual(len(self._portal_messages()), 1)

    def test_typed_data_is_trimmed(self):
        typed = self._other_input(name="  Asociados Lda ", city=" Lisboa")

        self._assert_saved(self._put_billing({"other": typed}))

        self.assertEqual(self._added().name, "Asociados Lda")
        self.assertEqual(self._added().city, "Lisboa")
        self.assertEqual(self.folio.invoice_partner_id.name, "Asociados Lda")

    def test_existing_contact_is_used_as_is_and_never_shown(self):
        existing = self.env["res.partner"].create(
            {
                "name": "Real Holder SA",
                "is_company": True,
                "vat": "PT501964843",
                "street": "Rua Real 9",
                "zip": "4000-001",
                "city": "Porto",
                "country_id": self.portugal.id,
                "email": "accounts@real.example.com",
            }
        )
        stored = existing.read(
            ["name", "vat", "street", "zip", "city", "country_id", "state_id", "email"]
        )
        partners_before = self.env["res.partner"].search_count([])
        typed = self._other_input()

        response = self._put_billing({"other": typed})

        self._assert_saved(response)
        self.assertEqual(self.folio.invoice_partner_id, existing)
        self.assertEqual(self._invoiced_to(), existing)
        existing.invalidate_recordset()
        self.assertEqual(
            existing.read(
                [
                    "name",
                    "vat",
                    "street",
                    "zip",
                    "city",
                    "country_id",
                    "state_id",
                    "email",
                ]
            ),
            stored,
        )
        self.assertEqual(self.env["res.partner"].search_count([]), partners_before)
        self.assertIn((typed["name"], True), self._recipients())
        self.assertNotIn("Real Holder", self._get_billing().text)

    def test_existing_vat_typed_with_separators_is_used_as_is(self):
        """A VAT is stored as base_vat compacts it, so the lookup does the
        same: an existing VAT typed with separators is answered as a new one
        and used as it is, never refused by the VAT uniqueness, which runs in
        tests only with ``test_vat``."""
        self.default_fastapi_odoo_env = self.env(
            context=dict(self.env.context, test_vat=True)
        )
        existing = self.env["res.partner"].create(
            {
                "name": "Real Holder SA",
                "is_company": True,
                "vat": "PT501964843",
                "street": "Rua Real 9",
                "city": "Porto",
                "country_id": self.portugal.id,
            }
        )
        fields_read = ["name", "vat", "street", "city", "country_id", "state_id"]
        stored = existing.read(fields_read)
        partners_before = self.env["res.partner"].search_count([])
        typed_numbers = ("PT 501964843", "PT-501964843", "PT501 964843", "501 964 843")
        for offset, number in enumerate(typed_numbers, start=4):
            with self.subTest(number=number):
                folio = self._create_folio([(self.double, offset * 3, 2, 2, 0)])
                typed = self._other_input(fiscalDocumentNumber=number)

                response = self._put_billing({"other": typed}, folio=folio)

                self._assert_saved(response)
                self.assertEqual(folio.invoice_partner_id, existing)
                self.assertEqual(self._invoiced_to(folio), existing)
        existing.invalidate_recordset()
        self.assertEqual(existing.read(fields_read), stored)
        self.assertEqual(self.env["res.partner"].search_count([]), partners_before)

        # A new VAT typed alike gets the same answer and a new contact.
        response = self._put_billing(
            {"other": self._other_input(fiscalDocumentNumber="PT 500 000 000")}
        )

        self._assert_saved(response)
        self.assertNotEqual(self.folio.invoice_partner_id, existing)
        self.assertEqual(self.folio.invoice_partner_id.vat, "PT500000000")

    def test_vat_with_the_code_of_another_country_finds_its_contact(self):
        """The VAT uniqueness takes a VAT with the code of another country as
        the number without it in the country typed, and so does the lookup:
        the contact is used as it is, and the answer is the one of a new
        VAT."""
        self.default_fastapi_odoo_env = self.env(
            context=dict(self.env.context, test_vat=True)
        )
        existing = self._create_person(
            "Mallory", "Stranger", country_id=self.portugal.id, vat="501964843"
        )
        for offset, (number, held) in enumerate(
            (("AF500000000", False), ("AF501964843", True)), start=4
        ):
            with self.subTest(number=number):
                folio = self._create_folio([(self.double, offset * 3, 2, 2, 0)])
                typed = self._other_input(fiscalDocumentNumber=number)

                response = self._put_billing({"other": typed}, folio=folio)

                self._assert_saved(response)
                self.assertEqual(folio.invoice_partner_id == existing, held)
        self.assertEqual(existing.vat, "501964843")
        self.assertEqual(existing.name, "Mallory Stranger")

    def test_contact_that_cannot_be_created_is_answered_as_an_invalid_number(self):
        """A constraint the lookup did not foresee, as the VAT uniqueness,
        is never answered with its message."""
        uniqueness = ValidationError("The VAT PT501964843 already exists in Mallory")

        with patch.object(
            type(self.env["res.partner"]),
            "set_fiscal_document_data",
            side_effect=uniqueness,
        ):
            response = self._put_billing({"other": self._other_input()})

        body = self._assert_invalid(
            response, [{"field": "fiscalDocumentNumber", "code": "invalidVat"}]
        )
        self.assertNotIn("Mallory", response.text)
        self.assertNotIn("already exists", str(body))
        self._assert_nothing_saved()
        self.assertFalse(
            self.env["res.partner"].search([("name", "=", "Asociados Lda")])
        )

    def test_added_companies_stay_listed(self):
        """Choosing someone else, or adding another one, loses none."""
        holder = self._set_holder(vat="PT501964843")
        self._assert_saved(self._put_billing({"other": self._french_input()}))
        company = self.folio.invoice_partner_id
        self._assert_saved(
            self._put_billing(
                {"other": self._other_input(fiscalDocumentNumber="PT500000000")}
            )
        )

        self._assert_saved(self._choose("Ana Silva"))

        self.assertEqual(self.folio.invoice_partner_id, holder)
        self.assertEqual(self._invoiced_to(), holder)
        self.assertEqual(
            self._recipients(),
            [("Ana Silva", True), ("Société", True), ("Asociados Lda", True)],
        )

        self._assert_saved(self._choose("Société"))

        self.assertEqual(self.folio.invoice_partner_id, company)
        self.assertEqual(self._invoiced_to(), company)
        self.assertEqual(len(self._added()), 2)
        self.assertEqual(len(self._portal_messages()), 4)

    def test_company_typed_again_replaces_the_one_added(self):
        """With its name, or with its document, typed in any form."""
        self._assert_saved(self._put_billing({"other": self._other_input()}))
        first = self._added()
        for values in (
            {"name": "asociados  LDA", "fiscalDocumentNumber": "PT500000000"},
            {"name": "Associates", "fiscalDocumentNumber": "500 000 000"},
        ):
            with self.subTest(values=values):
                self._assert_saved(
                    self._put_billing({"other": self._other_input(**values)})
                )

                self.assertFalse(first.exists())
                self.assertEqual(self._added().name, values["name"])
                self.assertEqual(
                    self._get_billing().json()["recipientId"],
                    f"added:{self._added().id}",
                )
                self.assertEqual(
                    self.folio.invoice_partner_id, self._added().partner_id
                )
                first = self._added()

    def test_lines_replaced_never_depend_on_the_contacts(self):
        """A line replaces the one added with the same document typed, not
        the one with the same contact: the list is the same whether a
        contact has the documents or not."""
        self.default_fastapi_odoo_env = self.env(
            context=dict(self.env.context, test_vat=True)
        )
        self._create_person(
            "Mallory",
            "Stranger",
            country_id=self.portugal.id,
            vat="PT501964843",
            id_numbers=self._id_number(self.tax_card, "123456789"),
        )
        for offset, (first, second, lines) in enumerate(
            (
                # One document typed in two forms: free, then held.
                ("500 000 000", "500000000", ["Associates"]),
                ("501 964 843", "501964843", ["Associates"]),
                # Two documents: free, then held by one contact.
                ("PT999999990", "PT100000010", ["Asociados Lda", "Associates"]),
                ("PT501964843", "PT123456789", ["Asociados Lda", "Associates"]),
            ),
            start=4,
        ):
            with self.subTest(first=first, second=second):
                folio = self._create_folio([(self.double, offset * 3, 2, 2, 0)])
                for name, number in (("Asociados Lda", first), ("Associates", second)):
                    typed = self._other_input(name=name, fiscalDocumentNumber=number)

                    self._assert_saved(self._put_billing({"other": typed}, folio))

                self.assertEqual(self._added(folio).mapped("name"), lines)

    def test_company_added_to_another_folio_is_kept(self):
        other_folio = self._create_folio([(self.single, 3, 1, 1, 0)])
        self._assert_saved(
            self._put_billing({"other": self._other_input()}, other_folio)
        )

        self._assert_saved(self._put_billing({"other": self._other_input()}))

        self.assertEqual(len(self._added(other_folio)), 1)
        self.assertEqual(len(self._added()), 1)

    # Validation

    def test_every_missing_field_is_answered(self):
        blank = {field: "  " for field in OTHER_FIELDS if field != "countryId"}
        for other in ({}, blank, None):
            with self.subTest(other=other):
                payload = {} if other is None else {"other": other}

                response = self._put_billing(payload)

                self._assert_invalid(
                    response,
                    [{"field": field, "code": "required"} for field in OTHER_FIELDS],
                )
                self._assert_nothing_saved()

    def test_too_long_text_is_answered_alike_for_any_document(self):
        """A new contact cannot be indexed with a very long name, and only a
        document that no contact has needs a new one."""
        self._create_person(
            "Mallory", "Stranger", country_id=self.portugal.id, vat="PT501964843"
        )
        for number in ("PT501964843", "PT500000000"):
            for length in (3000, 201):
                with self.subTest(number=number, length=length):
                    typed = self._other_input(
                        name=self._long_text(length), fiscalDocumentNumber=number
                    )

                    response = self._put_billing({"other": typed})

                    self._assert_invalid(
                        response, [{"field": "name", "code": "tooLong"}]
                    )
                    self._assert_nothing_saved()

    def test_every_text_field_has_a_maximum_length(self):
        fields = ("name", "fiscalDocumentNumber", "street", "zipCode", "city")
        typed = self._other_input(**dict.fromkeys(fields, self._long_text(201)))

        response = self._put_billing({"other": typed})

        self._assert_invalid(
            response, [{"field": field, "code": "tooLong"} for field in fields]
        )
        self._assert_nothing_saved()

    def test_text_of_the_maximum_length_is_saved(self):
        name = self._long_text(200)

        self._assert_saved(self._put_billing({"other": self._other_input(name=name)}))

        self.assertEqual(self.folio.invoice_partner_id.name, name)

    def test_unknown_document_type_or_country_count_as_missing(self):
        typed = self._other_input(fiscalDocumentType="driving_licence", countryId=-1)

        response = self._put_billing({"other": typed})

        self._assert_invalid(
            response,
            [
                {"field": "fiscalDocumentType", "code": "required"},
                {"field": "countryId", "code": "required"},
            ],
        )
        self._assert_nothing_saved()

    def test_state_is_required_in_a_country_with_states(self):
        response = self._put_billing({"other": self._other_input(stateId=None)})

        self._assert_invalid(response, [{"field": "stateId", "code": "required"}])
        self._assert_nothing_saved()

    def test_state_of_another_country_is_invalid(self):
        spanish_state = self.env["res.country.state"].search(
            [("country_id", "=", self.env.ref("base.es").id)], limit=1
        )
        french = self._other_input(
            fiscalDocumentNumber="FR40303265045",
            countryId=self.france.id,
            stateId=self.pt_state.id,
        )
        for other in (self._other_input(stateId=spanish_state.id), french):
            with self.subTest(country=other["countryId"]):
                response = self._put_billing({"other": other})

                self._assert_invalid(
                    response, [{"field": "stateId", "code": "invalidState"}]
                )
                self._assert_nothing_saved()

    def test_vat_is_checked_against_the_country(self):
        partners_before = self.env["res.partner"].search_count([])
        for number in ("PT501964840", "501964840", "FR40303265045"):
            with self.subTest(number=number):
                typed = self._other_input(fiscalDocumentNumber=number)

                response = self._put_billing({"other": typed})

                if number.startswith("FR"):
                    # A VAT with the prefix of its own country is checked
                    # against that country, as base_vat does.
                    self._assert_saved(response)
                    continue
                self._assert_invalid(
                    response, [{"field": "fiscalDocumentNumber", "code": "invalidVat"}]
                )
                self._assert_nothing_saved()
                self.assertEqual(
                    self.env["res.partner"].search_count([]), partners_before
                )

    def test_vat_with_wildcards_is_invalid(self):
        """The contact lookup takes ``%`` and ``_`` as wildcards, and ``\\``
        as their escape: a number with them would match the VAT of another
        contact."""
        usa = self.env.ref("base.us")
        other_contact = self.env["res.partner"].create(
            {"name": "Mallory Inc", "vat": "US12345", "country_id": usa.id}
        )
        state = self.env["res.country.state"].search(
            [("country_id", "=", usa.id)], limit=1
        )
        for number in (
            "%",
            "US%",
            "US1234_",
            "US1234\\5",
            "US1234\\",
            # The ``unaccent`` extension of PostgreSQL turns them into the
            # ones above.
            "US1234\u2216",
            "US1234\ufe68",
            "US1234\uff3c",
            "US\ufe6a",
            "US\uff05",
            "US1234\uff3f",
        ):
            with self.subTest(number=number):
                typed = self._other_input(
                    fiscalDocumentNumber=number, countryId=usa.id, stateId=state.id
                )

                response = self._put_billing({"other": typed})

                self._assert_invalid(
                    response, [{"field": "fiscalDocumentNumber", "code": "invalidVat"}]
                )
                self.assertNotEqual(self.folio.invoice_partner_id, other_contact)
                self._assert_nothing_saved()

    # Lock

    def _assert_conflict(self, response, type_):
        body = self._assert_problem(response, status.HTTP_409_CONFLICT, type_)
        self._assert_nothing_saved()
        return body

    def test_locked_once_a_guest_checks_out(self):
        self._set_holder(vat="PT501964843")
        self.folio.reservation_ids.write({"state": "done"})

        response = self._choose("Ana Silva")

        body = self._assert_conflict(response, "/errors/billing-locked")
        self.assertEqual(body["lock"], "checkedOut")

    def test_locked_once_a_line_is_invoiced(self):
        self._set_holder(vat="PT501964843")
        night_line = self.folio.sale_line_ids.filtered(
            lambda line: not line.display_type
        )[:1]
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE folio_sale_line SET qty_invoiced = 1 WHERE id = %s",
            (night_line.id,),
        )

        response = self._put_billing({"other": self._other_input()})

        body = self._assert_conflict(response, "/errors/billing-locked")
        self.assertEqual(body["lock"], "invoiced")

    def test_agency_invoiced_folio_cannot_be_changed(self):
        holder = self._set_holder(vat="PT501964843")
        self.folio.invoice_to_agency = True

        response = self._put_billing({"recipientId": f"partner:{holder.id}"})

        self._assert_conflict(response, "/errors/billing-unavailable")
