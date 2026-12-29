from fastapi import status

from odoo.addons.pms_fastapi.tests.common import CommonTestPmsApi


class TestContactIdNumberSupportNumber(CommonTestPmsApi):
    """The support number of Spanish identity documents, in the contact id
    numbers endpoints. pms_fastapi keeps it in its contract and this module
    stores it."""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.test_partner = cls.env["res.partner"].create(
            {"firstname": "John", "lastname": "Doe", "company_type": "person"}
        )
        cls.country_es = cls.env.ref("base.es")
        cls.category = cls.env["res.partner.id_category"].create(
            {"name": "National ID", "code": "NIDES", "country_ids": [(6, 0, [])]}
        )
        cls.other_category = cls.env["res.partner.id_category"].create(
            {"name": "Residence permit", "code": "RPES", "country_ids": [(6, 0, [])]}
        )
        cls.id_number = cls.env["res.partner.id_number"].create(
            {
                "name": "12345678Z",
                "support_number": "ABC-001",
                "category_id": cls.category.id,
                "country_id": cls.country_es.id,
                "partner_id": cls.test_partner.id,
            }
        )

    def test_support_number_is_reported(self):
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.get(f"/contacts/{self.test_partner.id}/id-numbers")
            self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
            item = next(i for i in response.json() if i["id"] == self.id_number.id)
            self.assertEqual(item["supportNumber"], "ABC-001")

    def test_support_number_is_stored_on_create(self):
        payload = {
            "name": "ES-XYZ-777",
            "category": self.other_category.id,
            "supportNumber": "DOC-777",
            "country": self.country_es.id,
        }
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.post(
                f"/contacts/{self.test_partner.id}/id-numbers", json=payload
            )
            self.assertEqual(
                response.status_code, status.HTTP_201_CREATED, response.text
            )
            self.assertEqual(response.json().get("supportNumber"), "DOC-777")
            record = self.env["res.partner.id_number"].browse(response.json()["id"])
            self.assertEqual(record.support_number, "DOC-777")

    def test_support_number_is_updated_only_when_sent(self):
        with self._create_test_client() as test_client:
            self._login(test_client)
            url = f"/contacts/{self.test_partner.id}/id-numbers/{self.id_number.id}"
            response = test_client.patch(url, json={"name": "12345678Z"})
            self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
            self.assertEqual(response.json().get("supportNumber"), "ABC-001")
            response = test_client.patch(url, json={"supportNumber": "SUP-999"})
            self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
            self.assertEqual(response.json().get("supportNumber"), "SUP-999")


class TestDuplicateFiscalNumber(CommonTestPmsApi):
    """The duplicate check of fiscal numbers also covers the Spanish
    identification types other than the VAT."""

    def test_passport_duplicate_is_found(self):
        partner = self.env["res.partner"].create(
            {
                "firstname": "Pass",
                "lastname": "Dup",
                "aeat_identification_type": "03",
                "aeat_identification": "DUP-PASS-001",
            }
        )
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.get(
                "/contacts/duplicate/fiscal-number",
                params={"type": "passport", "number": "DUP-PASS-001"},
            )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertEqual(response.json()["id"], partner.id)
