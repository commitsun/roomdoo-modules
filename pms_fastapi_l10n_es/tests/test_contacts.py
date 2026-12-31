from contextlib import contextmanager
from unittest.mock import patch

from fastapi import status

from odoo.addons.fastapi.context import odoo_env_ctx
from odoo.addons.pms_fastapi.schemas.agency import AgencyIdImage
from odoo.addons.pms_fastapi.schemas.contact import ContactDetail, ContactInsert
from odoo.addons.pms_fastapi.tests.common import CommonTestPmsApi


class TestContactsEndpoints(CommonTestPmsApi):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.test_partner_vat = cls.env["res.partner"].create(
            {
                "firstname": "john",
                "lastname": "doe",
                "lastname2": "any",
                "vat": "ES12345678Z",
            }
        )
        cls.test_partner_aeat = cls.env["res.partner"].create(
            {
                "firstname": "john",
                "lastname": "doe",
                "lastname2": "any",
                "aeat_identification_type": "03",
                "aeat_identification": "ABC123456",
            }
        )

    def test_get_contact_fiscal_data(self):
        with self._create_test_client() as test_client:
            response = self._login(test_client)
            response = test_client.get(f"/contacts/{self.test_partner_vat.id}")
            self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
            self.assertEqual(response.json().get("fiscalIdNumber"), "ES12345678Z")
            self.assertEqual(response.json().get("fiscalIdNumberType"), "vat")
            response = test_client.get(f"/contacts/{self.test_partner_aeat.id}")
            self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
            self.assertEqual(response.json().get("fiscalIdNumber"), "ABC123456")
            self.assertEqual(response.json().get("fiscalIdNumberType"), "passport")

    def test_update_aeat_identification(self):
        with self._create_test_client() as test_client:
            response = self._login(test_client)
            response = test_client.patch(
                f"/contacts/{self.test_partner_aeat.id}",
                json={"fiscalIdNumberType": "another_document"},
            )
            self.env.invalidate_all()
            self.assertEqual(
                response.json().get("fiscalIdNumberType"), "another_document"
            )
            self.assertEqual(response.json().get("fiscalIdNumber"), "ABC123456")
            self.assertEqual(self.test_partner_aeat.aeat_identification_type, "06")
            self.assertEqual(self.test_partner_aeat.aeat_identification, "ABC123456")

            response = test_client.patch(
                f"/contacts/{self.test_partner_aeat.id}",
                json={"fiscalIdNumber": "XYZ987654"},
            )
            self.env.invalidate_all()
            self.assertEqual(
                response.json().get("fiscalIdNumberType"), "another_document"
            )
            self.assertEqual(response.json().get("fiscalIdNumber"), "XYZ987654")
            self.assertEqual(self.test_partner_aeat.aeat_identification_type, "06")
            self.assertEqual(self.test_partner_aeat.aeat_identification, "XYZ987654")

            response = test_client.patch(
                f"/contacts/{self.test_partner_aeat.id}",
                json={"fiscalIdNumber": "ABC123456", "fiscalIdNumberType": "passport"},
            )
            self.env.invalidate_all()
            self.assertEqual(response.json().get("fiscalIdNumberType"), "passport")
            self.assertEqual(response.json().get("fiscalIdNumber"), "ABC123456")
            self.assertEqual(self.test_partner_aeat.aeat_identification_type, "03")
            self.assertEqual(self.test_partner_aeat.aeat_identification, "ABC123456")

    def test_update_vat_identification(self):
        with self._create_test_client() as test_client:
            response = self._login(test_client)
            response = test_client.patch(
                f"/contacts/{self.test_partner_vat.id}",
                json={"fiscalIdNumber": "ES87654321X"},
            )
            self.env.invalidate_all()
            self.assertEqual(response.json().get("fiscalIdNumberType"), "vat")
            self.assertEqual(response.json().get("fiscalIdNumber"), "ES87654321X")
            self.assertEqual(self.test_partner_vat.vat, "ES87654321X")

    def test_change_vat_to_aeat_identification(self):
        with self._create_test_client() as test_client:
            response = self._login(test_client)
            response = test_client.patch(
                f"/contacts/{self.test_partner_vat.id}",
                json={"fiscalIdNumber": "ABC1234567", "fiscalIdNumberType": "passport"},
            )
            self.env.invalidate_all()
            self.assertEqual(response.json().get("fiscalIdNumberType"), "passport")
            self.assertEqual(response.json().get("fiscalIdNumber"), "ABC1234567")
            self.assertEqual(self.test_partner_vat.vat, False)
            self.assertEqual(self.test_partner_vat.aeat_identification_type, "03")
            self.assertEqual(self.test_partner_vat.aeat_identification, "ABC1234567")

    def test_change_aeat_identification_to_vat(self):
        with self._create_test_client() as test_client:
            response = self._login(test_client)
            response = test_client.patch(
                f"/contacts/{self.test_partner_aeat.id}",
                json={"fiscalIdNumber": "ES87654321X", "fiscalIdNumberType": "vat"},
            )
            self.env.invalidate_all()
            self.assertEqual(response.json().get("fiscalIdNumberType"), "vat")
            self.assertEqual(response.json().get("fiscalIdNumber"), "ES87654321X")
            self.assertEqual(self.test_partner_aeat.vat, "ES87654321X")
            self.assertEqual(self.test_partner_aeat.aeat_identification_type, False)
            self.assertEqual(self.test_partner_aeat.aeat_identification, False)

    @contextmanager
    def _without_partner_fields(self, *names):
        """Look like a database without the Spanish modules.

        The extendable classes can be shared by every database of the process,
        so these schemas also run where the Spanish fields do not exist.
        """
        partner_class = type(self.env["res.partner"])
        fields = {
            name: field
            for name, field in partner_class._fields.items()
            if name not in names
        }
        token = odoo_env_ctx.set(self.env)
        try:
            with patch.object(partner_class, "_fields", fields):
                yield
        finally:
            odoo_env_ctx.reset(token)

    def test_contact_detail_without_aeat_fields(self):
        with self._without_partner_fields(
            "aeat_identification_type", "aeat_identification"
        ):
            contact = ContactDetail.from_res_partner(self.test_partner_aeat)
        self.assertNotEqual(contact.fiscalIdNumberType, "passport")
        self.assertNotEqual(contact.fiscalIdNumber, "ABC123456")

    def test_contact_trade_name_without_comercial_field(self):
        contact = ContactInsert(
            contactType="company", name="Acme", comercial="Acme Trade"
        )
        with self._without_partner_fields():
            self.assertEqual(contact.to_res_partner().get("comercial"), "Acme Trade")
        with self._without_partner_fields("comercial"):
            self.assertNotIn("comercial", contact.to_res_partner())

    def test_agency_name_without_comercial_field(self):
        self.test_partner_vat.comercial = "Trade name"
        data = AgencyIdImage.parse_common_fields(self.test_partner_vat)
        self.assertEqual(data["name"], "Trade name")
        with self._without_partner_fields("comercial"):
            data = AgencyIdImage.parse_common_fields(self.test_partner_vat)
        self.assertEqual(data["name"], self.test_partner_vat.name)
