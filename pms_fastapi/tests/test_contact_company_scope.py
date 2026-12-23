from fastapi import status

from odoo.exceptions import AccessDenied

from odoo.addons.pms_fastapi.schemas.guest import GuestSearch
from odoo.addons.pms_fastapi.tests.common import CommonTestCheckin, CommonTestPmsApi


class TestContactIdNumberCompanyScope(CommonTestPmsApi):
    """Contacts without a company are shared by the whole instance; a contact
    of a company the user is not in is not found through its id numbers, and
    the duplicate checks only answer for whole numbers of contacts the user
    may reach."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.other_company = cls.env["res.company"].create({"name": "Contact company 2"})
        cls.country = cls.env.ref("base.fr")
        cls.category = cls.env["res.partner.id_category"].create(
            {"name": "Scope document", "code": "SCD"}
        )
        cls.other_category = cls.env["res.partner.id_category"].create(
            {"name": "Scope second document", "code": "SCD2"}
        )
        Partner = cls.env["res.partner"]
        cls.shared = Partner.create({"name": "Shared holder", "vat": "ESA12345674"})
        cls.own = Partner.create(
            {"name": "Own company holder", "company_id": cls.test_company.id}
        )
        cls.foreign = Partner.create(
            {
                "name": "Other company holder",
                "company_id": cls.other_company.id,
                "vat": "ESB12345674",
            }
        )
        cls.shared_number = cls._id_number(cls.shared, "SHARED-001")
        cls.foreign_number = cls._id_number(cls.foreign, "FOREIGN-001")

    @classmethod
    def _id_number(cls, partner, number, **context):
        return (
            cls.env["res.partner.id_number"]
            .with_context(**context)
            .create(
                {
                    "name": number,
                    "category_id": cls.category.id,
                    "country_id": cls.country.id,
                    "partner_id": partner.id,
                }
            )
        )

    def _duplicate_id_number(self, test_client, number):
        return test_client.get(
            "/contacts/duplicate/id-numbers",
            params={
                "category": self.category.id,
                "number": number,
                "country": self.country.id,
            },
        )

    def _duplicate_vat(self, test_client, number):
        return test_client.get(
            "/contacts/duplicate/fiscal-number",
            params={
                "type": "vat",
                "number": number,
                "country": self.env.ref("base.es").id,
            },
        )

    # /contacts/{contact_id}/id-numbers

    def test_id_numbers_of_another_company_contact_are_not_found(self):
        base = f"/contacts/{self.foreign.id}/id-numbers"
        number_url = f"{base}/{self.foreign_number.id}"
        with self._create_test_client() as test_client:
            self._login(test_client)
            responses = {
                "GET": test_client.get(base),
                "POST": test_client.post(
                    base,
                    json={
                        "name": "FOREIGN-002",
                        "category": self.category.id,
                        "country": self.country.id,
                    },
                ),
                "PATCH": test_client.patch(number_url, json={"name": "CHANGED"}),
                "PUT": test_client.put(f"{number_url}/set-fiscal-number"),
                "DELETE": test_client.delete(number_url),
            }
        for method, response in responses.items():
            with self.subTest(method=method):
                self.assertEqual(
                    response.status_code, status.HTTP_404_NOT_FOUND, response.text
                )
                self.assertEqual(response.json()["detail"], "contact not found")
        self.env.invalidate_all()
        self.assertEqual(self.foreign.id_numbers.mapped("name"), ["FOREIGN-001"])

    def test_adding_an_id_number_to_an_unknown_contact_is_not_found(self):
        missing_id = self.env["res.partner"].search([], order="id desc", limit=1).id
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.post(
                f"/contacts/{missing_id + 1000}/id-numbers",
                json={
                    "name": "NOBODY-001",
                    "category": self.category.id,
                    "country": self.country.id,
                },
            )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND, response.text)

    def test_id_numbers_of_shared_and_own_company_contacts_are_served(self):
        with self._create_test_client() as test_client:
            self._login(test_client)
            for partner in (self.shared, self.own):
                with self.subTest(partner=partner.name):
                    response = test_client.post(
                        f"/contacts/{partner.id}/id-numbers",
                        json={
                            "name": f"NEW-{partner.id}",
                            "category": self.other_category.id,
                            "country": self.country.id,
                        },
                    )
                    self.assertEqual(
                        response.status_code, status.HTTP_201_CREATED, response.text
                    )
                    response = test_client.get(f"/contacts/{partner.id}/id-numbers")
                    self.assertEqual(
                        response.status_code, status.HTTP_200_OK, response.text
                    )
                    self.assertTrue(response.json())

    # /contacts/duplicate/*

    def test_a_whole_number_finds_its_holder_in_any_case(self):
        with self._create_test_client() as test_client:
            self._login(test_client)
            for number in ("SHARED-001", "shared-001"):
                with self.subTest(number=number):
                    response = self._duplicate_id_number(test_client, number)
                    self.assertEqual(
                        response.status_code, status.HTTP_200_OK, response.text
                    )
                    self.assertEqual(
                        response.json(),
                        {"id": self.shared.id, "name": self.shared.display_name},
                    )
            response = self._duplicate_vat(test_client, "A12345674")
            self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
            self.assertEqual(response.json()["id"], self.shared.id)

    def test_wildcards_find_nobody(self):
        with self._create_test_client() as test_client:
            self._login(test_client)
            for number in ("%", "SHARED%", "SHARED_001", "SHARED\\-001"):
                with self.subTest(number=number):
                    response = self._duplicate_id_number(test_client, number)
                    self.assertEqual(
                        response.status_code, status.HTTP_204_NO_CONTENT, response.text
                    )
            for number in ("%", "A1234567_"):
                with self.subTest(number=number):
                    response = self._duplicate_vat(test_client, number)
                    self.assertEqual(
                        response.status_code, status.HTTP_204_NO_CONTENT, response.text
                    )

    def test_a_holder_of_another_company_is_not_told(self):
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = self._duplicate_id_number(test_client, "FOREIGN-001")
            self.assertEqual(
                response.status_code, status.HTTP_204_NO_CONTENT, response.text
            )
            response = self._duplicate_vat(test_client, "B12345674")
            self.assertEqual(
                response.status_code, status.HTTP_204_NO_CONTENT, response.text
            )

    def test_several_holders_give_the_first_one(self):
        other = self.env["res.partner"].create({"name": "Second holder"})
        self._id_number(other, "SHARED-001", partner_merge_in_progress=True)
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = self._duplicate_id_number(test_client, "SHARED-001")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertIn(response.json()["id"], (self.shared | other).ids)


class TestGuestPropertyScope(CommonTestCheckin):
    """Guests are data of the properties they stayed at: the property filter
    is checked, and no filter brings guests of other properties."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Partner = cls.env["res.partner"]
        cls.own_guest = Partner.create(
            {"name": "Own property guest", "phone": "+34 600 555 111"}
        )
        cls.guest.write({"partner_id": cls.own_guest.id})
        other_user = cls._create_other_property_user(same_company=True)
        cls.other_property = other_user.pms_property_ids
        room_type = cls.env["pms.room.type"].create(
            {
                "pms_property_ids": [cls.other_property.id],
                "name": "Other Double",
                "default_code": "ODBL",
                "class_id": cls.room_type_class.id,
            }
        )
        room = cls.env["pms.room"].create(
            {
                "pms_property_id": cls.other_property.id,
                "name": "201",
                "room_type_id": room_type.id,
                "capacity": 2,
            }
        )
        customer = Partner.create({"name": "Other property customer"})
        folio = cls.env["pms.folio"].create(
            {
                "pms_property_id": cls.other_property.id,
                "partner_name": customer.name,
                "partner_id": customer.id,
            }
        )
        reservation = cls._create_reservation(folio, room)
        cls.other_guest = Partner.create(
            {"name": "Other property guest", "phone": "+34 600 555 999"}
        )
        reservation.checkin_partner_ids[:1].write({"partner_id": cls.other_guest.id})

    def _guest_ids(self, test_client, **params):
        response = test_client.get("/guests", params=params)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        return {item["id"] for item in response.json()["items"]}

    def test_guests_of_another_property_are_refused(self):
        # The dispatcher answers AccessDenied with 403 {"detail": "AccessError"}.
        with self._create_test_client() as test_client:
            self._login(test_client)
            with self.assertRaises(AccessDenied):
                test_client.get(
                    "/guests", params={"pmsPropertyId": self.other_property.id}
                )

    def test_a_phone_search_keeps_to_the_user_properties(self):
        with self._create_test_client() as test_client:
            self._login(test_client)
            for params in (
                {"pmsPropertyId": self.test_property.id, "globalSearch": "600555"},
                {"globalSearch": "600555"},
            ):
                with self.subTest(params=params):
                    found = self._guest_ids(test_client, **params)
                    self.assertIn(self.own_guest.id, found)
                    self.assertNotIn(self.other_guest.id, found)

    def test_the_guest_count_refuses_another_property(self):
        helper = self.env(user=self.test_user)["pms_api_guest.guest_router.helper"]
        with self.assertRaises(AccessDenied):
            helper.new().count(GuestSearch(pmsPropertyId=self.other_property.id))
        self.assertEqual(
            helper.new().count(GuestSearch(pmsPropertyId=self.test_property.id)),
            helper.new().count(GuestSearch()),
        )
