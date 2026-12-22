from fastapi import status

from odoo.exceptions import ValidationError

from odoo.addons.pms_api_rest.models.pms_api_listing_limits import (
    PARAM_MASK_CONTACT,
    PARAM_MASK_CONTACT_EXEMPT,
    PARAM_MASK_CONTACT_EXEMPT_ADDRESSES,
    PARAM_MAX_PAGE_SIZE,
)
from odoo.addons.pms_fastapi.tests.common import CommonTestCheckin

INTEGRATION = "203.0.113.7"


class TestContactListingMask(CommonTestCheckin):
    """The contact listings are what can be read in bulk, so they only hint at
    the email, the phones, the VAT and the identity documents, the same way as
    the folio lists of the legacy API. Each contact keeps them in full."""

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
                "customer_rank": 1,
                "supplier_rank": 1,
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
        cls.guest.write({"partner_id": cls.holder.id})
        channel = cls.env["pms.sale.channel"].create(
            {"name": "Masked agency channel", "channel_type": "indirect"}
        )
        cls.agency = cls.env["res.partner"].create(
            {
                "name": "Masked Agency",
                "is_company": True,
                "is_agency": True,
                "sale_channel_id": channel.id,
                "email": "agency@example.org",
                "phone": "+34 981 000 456",
            }
        )

    def _set(self, key, value):
        self.env["ir.config_parameter"].sudo().set_param(key, value)

    def _list(self, path, partner, **params):
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.get(path, params=params)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        items = {item["id"]: item for item in response.json()["items"]}
        self.assertIn(partner.id, items)
        return items[partner.id]

    @staticmethod
    def _phones(item):
        return {phone["type"]: phone["number"] for phone in item["phones"]}

    def test_contacts_only_hint_at_the_email_and_phones(self):
        item = self._list("/contacts", self.holder, globalSearch="Masked")
        self.assertEqual(item["email"], "ho***@example.org")
        self.assertEqual(self._phones(item), {"phone": "***123", "mobile": "***789"})

    def test_customers_and_suppliers_only_hint_at_the_vat(self):
        for path in ("/customers", "/suppliers"):
            with self.subTest(path=path):
                item = self._list(path, self.holder, globalSearch="Masked")
                self.assertEqual(item["email"], "ho***@example.org")
                self.assertEqual(item["vat"], "***678")
                self.assertEqual(
                    self._phones(item), {"phone": "***123", "mobile": "***789"}
                )

    def test_guests_only_hint_at_the_documents(self):
        item = self._list("/guests", self.holder, globalSearch="Masked")
        self.assertEqual(
            [document["number"] for document in item["identificationDocuments"]],
            ["***567"],
        )
        self.assertEqual(self._phones(item), {"phone": "***123", "mobile": "***789"})

    def test_agencies_only_hint_at_the_email_and_phone(self):
        item = self._list("/agencies", self.agency, globalSearch="Masked")
        self.assertEqual(item["email"], "ag***@example.org")
        self.assertEqual(self._phones(item), {"phone": "***456"})

    def test_a_contact_without_details_stays_empty(self):
        self.holder.write({"email": False, "phone": False, "mobile": False})
        item = self._list("/contacts", self.holder, globalSearch="Masked")
        self.assertEqual(item["email"], "")
        self.assertEqual(item["phones"], [])

    def test_the_detail_keeps_the_values(self):
        with self._create_test_client() as test_client:
            self._login(test_client)
            detail = test_client.get(f"/contacts/{self.holder.id}").json()
            numbers = test_client.get(f"/contacts/{self.holder.id}/id-numbers").json()
        self.assertEqual(detail["email"], "holder@example.org")
        self.assertEqual(detail["fiscalIdNumber"], "ES12345678Z")
        self.assertEqual(
            self._phones(detail),
            {"phone": "+34 981 000 123", "mobile": "+34 600 123 789"},
        )
        self.assertEqual([number["name"] for number in numbers], ["X1234567L"])

    def test_the_switch_turns_it_off(self):
        self._set(PARAM_MASK_CONTACT, "0")
        item = self._list("/customers", self.holder, globalSearch="Masked")
        self.assertEqual(item["email"], "holder@example.org")
        self.assertEqual(item["vat"], "ES12345678Z")
        self.assertEqual(self._phones(item)["mobile"], "+34 600 123 789")

    def test_an_exempt_login_gets_the_values_from_its_address(self):
        self._set(PARAM_MASK_CONTACT_EXEMPT, f"someone, {self.test_user.login}")
        self._set(PARAM_MASK_CONTACT_EXEMPT_ADDRESSES, INTEGRATION)
        limits = type(self.env["pms.api.listing.limits"])
        self.patch(limits, "_client_address", lambda self: INTEGRATION)
        item = self._list("/guests", self.holder, globalSearch="Masked")
        self.assertEqual(
            [document["number"] for document in item["identificationDocuments"]],
            ["X1234567L"],
        )
        self.assertEqual(self._phones(item)["mobile"], "+34 600 123 789")

    def test_an_exempt_login_from_elsewhere_gets_hints(self):
        self._set(PARAM_MASK_CONTACT_EXEMPT, self.test_user.login)
        self._set(PARAM_MASK_CONTACT_EXEMPT_ADDRESSES, INTEGRATION)
        item = self._list("/contacts", self.holder, globalSearch="Masked")
        self.assertEqual(item["email"], "ho***@example.org")

    def test_the_page_size_is_bounded(self):
        """Out of bounds is an error (HTTP 400 through the dispatcher, which
        turns a ValidationError into it), never a silently shorter page."""
        self._set(PARAM_MAX_PAGE_SIZE, "2")
        with self._create_test_client() as test_client:
            self._login(test_client)
            for path in (
                "/contacts",
                "/customers",
                "/guests",
                "/suppliers",
                "/agencies",
            ):
                with self.subTest(path=path):
                    with self.assertRaises(ValidationError):
                        test_client.get(path, params={"page_size": 3})
                    response = test_client.get(path, params={"page_size": 2})
                    self.assertEqual(
                        response.status_code, status.HTTP_200_OK, response.text
                    )

    def test_the_default_page_size_bound_leaves_the_app_pages_alone(self):
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.get("/contacts", params={"page_size": 200})
            self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
            with self.assertRaises(ValidationError):
                test_client.get("/contacts", params={"page_size": 1001})
