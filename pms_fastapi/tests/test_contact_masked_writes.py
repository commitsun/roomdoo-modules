from fastapi import status

from odoo.exceptions import ValidationError

from odoo.addons.pms_fastapi.tests.common import CommonTestCheckin
from odoo.addons.pms_fastapi.utils import ApiProblem


class TestContactMaskedWrites(CommonTestCheckin):
    """A hint is never stored. Sent back as a masked response gave it, it
    leaves the stored value as it is; any other hint is refused, since keeping
    the stored value would drop what the user typed without a word."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        partners = cls.env["res.partner"].with_context(no_vat_validation=True)
        cls.holder = partners.create(
            {
                "firstname": "Masked",
                "lastname": "Holder",
                "email": "holder@example.org",
                "phone": "+34 981 000 123",
                "mobile": "+34 600 123 789",
                "vat": "ES12345678Z",
            }
        )
        cls.id_number = cls.env["res.partner.id_number"].create(
            {
                "name": "X1234567L",
                "category_id": cls.id_category.id,
                "country_id": cls.country_es.id,
                "partner_id": cls.holder.id,
            }
        )
        cls.guest.write(
            {
                "firstname": "Masked",
                "lastname": "Guest",
                "email": "guest@example.org",
                "mobile": "+34 600 555 321",
                "document_type": cls.id_category.id,
                "document_number": "Y7654987G",
            }
        )

    def _patch_contact(self, payload):
        with self._create_test_client() as test_client:
            self._login(test_client)
            return test_client.patch(f"/contacts/{self.holder.id}", json=payload)

    def test_a_contact_sent_back_with_hints_keeps_its_details(self):
        response = self._patch_contact(
            {
                "email": "ho***@example.org",
                "phones": [
                    {"type": "phone", "number": "***123"},
                    {"type": "mobile", "number": "+34 611 222 333"},
                ],
                "fiscalIdNumber": "***678",
                "fiscalIdNumberType": "vat",
                "internalNotes": "Edited with hints",
            }
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertEqual(self.holder.email, "holder@example.org")
        self.assertEqual(self.holder.phone, "+34 981 000 123")
        self.assertEqual(self.holder.mobile, "+34 611 222 333")
        self.assertEqual(self.holder.vat, "ES12345678Z")
        self.assertIn("Edited with hints", self.holder.comment)

    def test_a_hint_is_matched_whatever_its_case(self):
        response = self._patch_contact({"email": " HO***@EXAMPLE.ORG "})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertEqual(self.holder.email, "holder@example.org")

    def test_a_changed_hint_is_refused(self):
        for payload in (
            {"email": "hx***@example.org"},
            {"phones": [{"type": "mobile", "number": "***780"}]},
            {"fiscalIdNumber": "***000", "fiscalIdNumberType": "vat"},
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(ValidationError):
                    self._patch_contact(payload)
        self.assertEqual(self.holder.email, "holder@example.org")
        self.assertEqual(self.holder.mobile, "+34 600 123 789")
        self.assertEqual(self.holder.vat, "ES12345678Z")

    def test_a_hint_of_an_empty_value_is_refused(self):
        self.holder.phone = False
        with self.assertRaises(ValidationError):
            self._patch_contact({"phones": [{"type": "phone", "number": "***123"}]})
        self.assertFalse(self.holder.phone)

    def test_a_new_contact_never_stores_a_hint(self):
        with self._create_test_client() as test_client:
            self._login(test_client)
            with self.assertRaises(ValidationError):
                test_client.post(
                    "/contacts",
                    json={
                        "contactType": "person",
                        "name": "Copied",
                        "email": "ho***@example.org",
                    },
                )
        self.assertFalse(
            self.env["res.partner"].search([("email", "=", "ho***@example.org")])
        )

    def test_real_values_are_stored(self):
        response = self._patch_contact(
            {
                "email": "new@example.org",
                "fiscalIdNumber": "ES87654321X",
                "fiscalIdNumberType": "vat",
            }
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertEqual(self.holder.email, "new@example.org")
        self.assertEqual(self.holder.vat, "ES87654321X")

    def _id_number_url(self):
        return f"/contacts/{self.holder.id}/id-numbers/{self.id_number.id}"

    def test_a_document_sent_back_with_its_hint_keeps_its_number(self):
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.patch(
                self._id_number_url(),
                json={
                    "name": "***567",
                    "category": self.id_category.id,
                    "country": self.country_es.id,
                },
            )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertEqual(self.id_number.name, "X1234567L")
        self.assertEqual(response.json()["name"], "X1234567L")

    def test_a_document_number_never_stores_a_hint(self):
        with self._create_test_client() as test_client:
            self._login(test_client)
            with self.assertRaises(ValidationError):
                test_client.patch(self._id_number_url(), json={"name": "***000"})
            with self.assertRaises(ValidationError):
                test_client.post(
                    f"/contacts/{self.holder.id}/id-numbers",
                    json={
                        "name": "***567",
                        "category": self.id_category.id,
                        "country": self.country_es.id,
                    },
                )
        self.assertEqual(self.holder.id_numbers.mapped("name"), ["X1234567L"])

    def _patch_guest(self, payload):
        with self._create_test_client() as test_client:
            self._login(test_client)
            return test_client.patch(
                self._base_url(checkin_partner=self.guest), json=payload
            )

    def test_a_guest_sent_back_with_hints_keeps_its_details(self):
        response = self._patch_guest(
            {
                "email": "gu***@example.org",
                "mobile": "***321",
                "documentNumber": "***987",
                "city": "Lugo",
            }
        )
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertEqual(self.guest.email, "guest@example.org")
        self.assertEqual(self.guest.mobile, "+34 600 555 321")
        self.assertEqual(self.guest.document_number, "Y7654987G")
        self.assertEqual(self.guest.city, "Lugo")

    def test_a_guest_never_stores_a_changed_hint(self):
        for payload in (
            {"email": "gx***@example.org"},
            {"mobile": "***000"},
            {"documentNumber": "***000"},
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(ValidationError):
                    self._patch_guest(payload)
        self.assertEqual(self.guest.email, "guest@example.org")
        self.assertEqual(self.guest.document_number, "Y7654987G")

    def test_no_invoice_mail_goes_to_a_hint(self):
        helper = self.env["pms_api_invoice.invoice_router.helper"].new()
        with self.assertRaises(ApiProblem) as raised:
            helper._resolve_free_emails(["real@example.org", "ho***@example.org"])
        self.assertEqual(raised.exception.response.status_code, 422)
        self.assertEqual(
            helper._resolve_free_emails(["real@example.org"]), ["real@example.org"]
        )
