from fastapi import status

from odoo.addons.pms_api_rest.models.pms_api_contact_reveal import (
    PARAM_REVEAL_LIMIT_NO_2FA,
    PARAM_REVEAL_MODE,
)
from odoo.addons.pms_fastapi.tests.common import CommonTestCheckin


class TestContactRevealDetails(CommonTestCheckin):
    """The endpoints that give the details of a contact count it among the
    contacts the user saw in full this hour; past the limit, when it is
    enforced, they come with hints. The listings never count."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        partners = cls.env["res.partner"].with_context(no_vat_validation=True)
        cls.holder = partners.create(
            {
                "firstname": "Revealed",
                "lastname": "Holder",
                "email": "holder@example.org",
                "phone": "+34 981 000 123",
                "mobile": "+34 600 123 789",
                "vat": "ES12345678Z",
            }
        )
        cls.env["res.partner.id_number"].create(
            {
                "name": "X1234567L",
                "category_id": cls.id_category.id,
                "country_id": cls.country_es.id,
                "partner_id": cls.holder.id,
            }
        )
        cls.other = cls.env["res.partner"].create(
            {"name": "Revealed Other", "email": "other@example.org"}
        )
        cls.guest.write(
            {
                "firstname": "Revealed",
                "lastname": "Guest",
                "email": "guest@example.org",
                "mobile": "+34 600 555 321",
                "document_type": cls.id_category.id,
                "document_number": "Y7654987G",
            }
        )
        cls.folio.partner_id.email = "customer@example.org"

    def setUp(self):
        super().setUp()
        # The counts are kept on a cursor of their own, which shares the
        # transaction of the test only in the test mode of the registry
        self.registry.enter_test_mode(self.cr)
        self.addCleanup(self.registry.leave_test_mode)

    def _set(self, key, value):
        self.env["ir.config_parameter"].sudo().set_param(key, value)

    def _enforce(self, limit):
        self._set(PARAM_REVEAL_MODE, "enforce")
        self._set(PARAM_REVEAL_LIMIT_NO_2FA, str(limit))

    def _get(self, *paths):
        with self._create_test_client() as test_client:
            self._login(test_client)
            responses = [test_client.get(path) for path in paths]
        for response in responses:
            self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        return [response.json() for response in responses]

    def _rows(self):
        return self.env["pms.api.contact.reveal"].search(
            [("user_id", "=", self.test_user.id)]
        )

    @staticmethod
    def _phones(body):
        return {phone["type"]: phone["number"] for phone in body["phones"]}

    def test_the_contact_detail_is_masked_past_the_limit(self):
        self._enforce(0)
        detail, numbers = self._get(
            f"/contacts/{self.holder.id}", f"/contacts/{self.holder.id}/id-numbers"
        )
        self.assertEqual(detail["email"], "ho***@example.org")
        self.assertEqual(self._phones(detail), {"phone": "***123", "mobile": "***789"})
        self.assertEqual(detail["fiscalIdNumber"], "***678")
        self.assertEqual([n["name"] for n in detail["idNumbers"]], ["***567"])
        self.assertEqual([n["name"] for n in numbers], ["***567"])
        self.assertEqual(detail["name"], "Revealed")

    def test_log_mode_counts_and_shows_in_full(self):
        self._set(PARAM_REVEAL_LIMIT_NO_2FA, "0")
        (detail,) = self._get(f"/contacts/{self.holder.id}")
        self.assertEqual(detail["email"], "holder@example.org")
        self.assertEqual(detail["fiscalIdNumber"], "ES12345678Z")
        self.assertEqual(self._rows().mapped("contact"), [self.holder])

    def test_one_contact_counts_once_across_endpoints(self):
        self._enforce(1)
        detail, numbers, other = self._get(
            f"/contacts/{self.holder.id}",
            f"/contacts/{self.holder.id}/id-numbers",
            f"/contacts/{self.other.id}",
        )
        self.assertEqual(detail["email"], "holder@example.org")
        self.assertEqual([n["name"] for n in numbers], ["X1234567L"])
        self.assertEqual(other["email"], "ot***@example.org")

    def test_a_masked_detail_saved_back_keeps_the_values(self):
        self._enforce(0)
        (detail,) = self._get(f"/contacts/{self.holder.id}")
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.patch(
                f"/contacts/{self.holder.id}",
                json={
                    "email": detail["email"],
                    "phones": detail["phones"],
                    "fiscalIdNumber": detail["fiscalIdNumber"],
                    "fiscalIdNumberType": detail["fiscalIdNumberType"],
                    "internalNotes": "Saved from a masked detail",
                },
            )
            self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
            number = self.holder.id_numbers
            response = test_client.patch(
                f"/contacts/{self.holder.id}/id-numbers/{number.id}",
                json={"name": detail["idNumbers"][0]["name"]},
            )
            self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
            self.assertEqual(response.json()["name"], "***567")
        self.assertEqual(self.holder.email, "holder@example.org")
        self.assertEqual(self.holder.mobile, "+34 600 123 789")
        self.assertEqual(self.holder.vat, "ES12345678Z")
        self.assertEqual(number.name, "X1234567L")
        self.assertIn("Saved from a masked detail", self.holder.comment)

    def test_the_guest_details_are_masked_past_the_limit(self):
        self._enforce(0)
        detail, guests = self._get(
            self._base_url(checkin_partner=self.guest),
            f"/reservations/{self.reservation.id}/guests",
        )
        self.assertEqual(detail["email"], "gu***@example.org")
        self.assertEqual(detail["mobile"], "***321")
        self.assertEqual(detail["documentNumber"], "***987")
        numbers = {
            guest["id"]: guest["identificationDocument"]["number"]
            for guest in guests
            if guest.get("identificationDocument")
        }
        self.assertEqual(numbers[self.guest.id], "***987")

    def test_the_folio_contacts_are_masked_past_the_limit(self):
        self._enforce(0)
        (contacts,) = self._get(f"/folios/{self.folio.id}/contacts")
        emails = {contact["id"]: contact["email"] for contact in contacts}
        self.assertEqual(emails[self.folio.partner_id.id], "cu***@example.org")

    def test_listings_do_not_count(self):
        self._enforce(0)
        self._get("/contacts?globalSearch=Revealed", "/guests?globalSearch=Revealed")
        self.assertFalse(self._rows())
