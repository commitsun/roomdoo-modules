from fastapi import status

from odoo.addons.pms_fastapi_customer_portal.tests.common import (
    CommonTestPortalBilling,
)

AEAT_PASSPORT = {"aeat_identification_type": "03", "aeat_identification": "X1234567"}


class TestPortalBillingSpain(CommonTestPortalBilling):
    """The Spanish fiscal documents in the billing data of the portal."""

    def setUp(self):
        super().setUp()
        self.spain = self.env.ref("base.es")
        self.madrid = self.env["res.country.state"].search(
            [("country_id", "=", self.spain.id)], limit=1
        )
        self.dni = self.env.ref("pms_partner_identification.document_type_national_id")
        self.nie = self.env.ref("pms_l10n_es.document_type_spanish_residence")
        self.passport = self.env.ref(
            "pms_partner_identification.document_type_passport"
        )

    def _set_holder(self, **values):
        holder = self._create_person(
            "Ana", "Pérez", **dict({"country_id": self.spain.id}, **values)
        )
        self.folio.partner_id = holder
        return holder

    def _put_billing(self, payload):
        return self._request("PUT", self._billing_url(), json=payload)

    def _choose(self, name):
        return self._put_billing({"recipientId": self._recipient_id(name)})

    def _passport_input(self, **values):
        data = {
            "name": "Ann Lee",
            "fiscalDocumentType": "passport",
            "fiscalDocumentNumber": "X1234567",
            "street": "Avenida da Liberdade 1",
            "zipCode": "1250-096",
            "city": "Lisboa",
            "countryId": self.portugal.id,
            "stateId": self.portugal.state_ids[:1].id,
        }
        data.update(values)
        return data

    def _assert_saved(self, response):
        self.assertEqual(
            response.status_code, status.HTTP_204_NO_CONTENT, response.text
        )
        self.assertEqual(response.content, b"")

    def test_fiscal_document_types_of_the_spanish_staff_api(self):
        response = self._get(f"/portal/{self.folio.access_token}/fiscal-document-types")

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertEqual(
            response.json(),
            {
                "items": [
                    {"code": "vat"},
                    {"code": "passport"},
                    {"code": "residential_certificate"},
                    {"code": "another_document"},
                ]
            },
        )

    # Person of the booking

    def test_person_with_an_aeat_number_can_be_chosen(self):
        self._set_holder(**AEAT_PASSPORT)

        self.assertEqual(self._recipients(), [("Ana Pérez", True)])

    def test_dni_and_nie_let_a_person_be_chosen_and_a_passport_does_not(self):
        for category, number, selectable in (
            (self.dni, "12345678Z", True),
            (self.nie, "X1234567L", True),
            (self.passport, "X1234567", False),
        ):
            with self.subTest(category=category.name):
                self._set_holder(
                    id_numbers=self._id_number(category, number, self.spain)
                )

                self.assertEqual(self._recipients(), [("Ana Pérez", selectable)])

    def test_dni_is_copied_to_the_vat(self):
        """With the ES prefix for a contact without country."""
        for country, number, vat in (
            (self.spain, "12345678Z", "12345678Z"),
            (self.env["res.country"], "11765438H", "ES11765438H"),
        ):
            with self.subTest(country=country.code):
                holder = self._set_holder(
                    country_id=country.id,
                    id_numbers=self._id_number(self.dni, number, self.spain),
                )

                self._assert_saved(self._choose("Ana Pérez"))

                self.assertEqual(holder.vat, vat)
                self.assertEqual(self.folio.invoice_partner_id, holder)

    def test_dni_is_not_copied_over_an_aeat_number(self):
        holder = self._set_holder(
            id_numbers=self._id_number(self.dni, "12345678Z", self.spain),
            **AEAT_PASSPORT,
        )

        self._assert_saved(self._choose("Ana Pérez"))

        self.assertFalse(holder.vat)
        self.assertEqual(holder.aeat_identification, "X1234567")
        self.assertEqual(self.folio.invoice_partner_id, holder)

    # Company or person

    def _check_in_spaniard(self, guest, firstname, **values):
        self._patch_guest(
            guest,
            **dict(
                {
                    "firstname": firstname,
                    "lastname": "Pérez",
                    "lastname2": "Gómez",
                    "documentType": self.dni.id,
                    "documentCountry": self.spain.id,
                },
                **values,
            ),
        )
        ((name, selectable),) = (
            line for line in self._recipients() if line[0].startswith(firstname)
        )
        return name, selectable

    def test_dni_without_number_is_no_document(self):
        name, selectable = self._check_in_spaniard(self.guest, "Ana")

        self.assertFalse(selectable)
        response = self._choose(name)
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(
            response.json()["errors"],
            [{"field": "recipientId", "code": "recipientWithoutDocument"}],
        )
        self.assertFalse(self.folio.invoice_partner_id)

    def test_dni_without_country_is_no_document(self):
        """Whether a contact has the DNI or not: the one the check-in makes
        keeps it without country too."""
        self._create_person(
            "Mallory",
            "Stranger",
            id_numbers=self._id_number(self.dni, "87654321X", self.spain),
        )
        for guest, firstname, number in (
            (self.guest, "Ana", "12345678Z"),
            (self.other_guest, "Eva", "87654321X"),
        ):
            with self.subTest(number=number):
                name, selectable = self._check_in_spaniard(
                    guest, firstname, documentNumber=number, documentCountry=None
                )

                self.assertFalse(selectable)
                response = self._choose(name)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertFalse(self.folio.invoice_partner_id)

    def test_guest_is_saved_alike_after_clearing_its_dni_number(self):
        """Once it has given the document it can be chosen, whether a contact
        keeps it or not."""
        self._create_person(
            "Mallory",
            "Stranger",
            id_numbers=self._id_number(self.dni, "87654321X", self.spain),
        )
        for guest, firstname, number in (
            (self.guest, "Ana", "12345678Z"),
            (self.other_guest, "Eva", "87654321X"),
        ):
            with self.subTest(number=number):
                self._check_in_spaniard(guest, firstname, documentNumber=number)
                name, selectable = self._check_in_spaniard(
                    guest, firstname, documentNumber=None
                )

                self.assertTrue(selectable)
                self._assert_saved(self._choose(name))
                self.assertEqual(self.folio.invoice_partner_id.firstname, firstname)

    def test_spanish_passport_cannot_be_invoiced(self):
        typed = self._passport_input(countryId=self.spain.id, stateId=self.madrid.id)

        response = self._put_billing({"other": typed})

        body = self._assert_problem(
            response, status.HTTP_422_UNPROCESSABLE_ENTITY, "/errors/billing-invalid"
        )
        self.assertEqual(
            body["errors"], [{"field": "fiscalDocumentType", "code": "spanishPassport"}]
        )
        self.assertFalse(self.folio.portal_invoice_recipient)
        self.assertFalse(self.folio.invoice_partner_id)

    def test_foreign_passport_creates_a_person_with_its_aeat_number(self):
        response = self._put_billing({"other": self._passport_input()})

        self._assert_saved(response)
        contact = self.folio.invoice_partner_id
        self.assertEqual(
            (
                contact.is_company,
                contact.vat,
                contact.aeat_identification_type,
                contact.aeat_identification,
                contact.country_id,
            ),
            (False, False, "03", "X1234567", self.portugal),
        )
        self.assertIn(("Ann Lee", True), self._recipients())

    def test_contact_with_the_aeat_number_is_used_as_is(self):
        existing = self.env["res.partner"].create(
            {
                "name": "Mallory Stranger",
                "aeat_identification_type": "03",
                "aeat_identification": "X1234567",
                "street": "Rua Escondida 3",
                "country_id": self.portugal.id,
            }
        )
        partners_before = self.env["res.partner"].search_count([])

        response = self._put_billing({"other": self._passport_input()})

        self._assert_saved(response)
        self.assertEqual(self.folio.invoice_partner_id, existing)
        self.assertEqual(self.env["res.partner"].search_count([]), partners_before)
        existing.invalidate_recordset()
        self.assertEqual(
            (existing.name, existing.street), ("Mallory Stranger", "Rua Escondida 3")
        )
        self.assertIn(("Ann Lee", True), self._recipients())
        self.assertNotIn("Mallory", self._get_billing().text)
