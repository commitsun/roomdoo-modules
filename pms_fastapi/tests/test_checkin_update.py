import base64
import io
import json
from unittest import mock

from fastapi import status
from PIL import Image

from odoo.addons.pms.models.pms_checkin_partner import PmsCheckinPartner
from odoo.addons.pms_fastapi.routers.checkin import PmsApiCheckinRouterHelper

from .common import MANDATORY_FIELDS, CommonTestCheckin


def _png_base64():
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), "black").save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode()


class TestCheckinUpdateEndpoint(CommonTestCheckin):
    def _patch(self, payload, checkin_partner=None, folio=None, content_type=None):
        url = self._base_url(folio=folio, checkin_partner=checkin_partner or self.guest)
        with self._create_test_client() as test_client:
            self._login(test_client)
            if content_type:
                return test_client.patch(
                    url,
                    content=json.dumps(payload),
                    headers={"Content-Type": content_type},
                )
            return test_client.patch(url, json=payload)

    def _assert_problem(self, response, type_, field=None):
        self.assertEqual(
            response.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, response.text
        )
        self.assertEqual(response.json()["type"], type_)
        if field:
            self.assertEqual(response.json()["field"], field)

    def test_partial_update_keeps_other_fields(self):
        response = self._patch({"firstname": "Ann", "lastname": "Lee"})
        self.assertEqual(
            response.status_code, status.HTTP_204_NO_CONTENT, response.text
        )
        response = self._patch({"lastname": "Roe", "email": "ann@example.org"})
        self.assertEqual(
            response.status_code, status.HTTP_204_NO_CONTENT, response.text
        )
        self.assertEqual(self.guest.firstname, "Ann")
        self.assertEqual(self.guest.lastname, "Roe")
        self.assertEqual(self.guest.email, "ann@example.org")

    def test_null_clears_a_field(self):
        self.guest.write({"firstname": "Ann", "lastname": "Lee", "city": "Madrid"})
        response = self._patch({"city": None})
        self.assertEqual(
            response.status_code, status.HTTP_204_NO_CONTENT, response.text
        )
        self.assertFalse(self.guest.city)
        self.assertEqual(self.guest.firstname, "Ann")

    def test_empty_body_changes_nothing(self):
        self.guest.write({"firstname": "Ann"})
        response = self._patch({})
        self.assertEqual(
            response.status_code, status.HTTP_204_NO_CONTENT, response.text
        )
        self.assertEqual(self.guest.firstname, "Ann")
        self.assertFalse(self.guest.origin_input_data)

    def test_merge_patch_content_type_is_accepted(self):
        response = self._patch(
            {"firstname": "Ann"}, content_type="application/merge-patch+json"
        )
        self.assertEqual(
            response.status_code, status.HTTP_204_NO_CONTENT, response.text
        )
        self.assertEqual(self.guest.firstname, "Ann")

    def test_maps_ids_to_records(self):
        state = self.env["res.country.state"].search(
            [("country_id", "=", self.country_es.id)], limit=1
        )
        response = self._patch(
            {
                "gender": "male",
                "birthdate": "1985-03-02",
                "nationality": self.country_pt.id,
                "documentType": self.id_category.id,
                "documentNumber": "AB123",
                "documentCountry": self.country_pt.id,
                "country": self.country_es.id,
                "state": state.id,
                "city": "Madrid",
                "street": "Main 1",
                "zipCode": "28001",
            }
        )
        self.assertEqual(
            response.status_code, status.HTTP_204_NO_CONTENT, response.text
        )
        guest = self.guest
        self.assertEqual(guest.gender, "male")
        self.assertEqual(str(guest.birthdate_date), "1985-03-02")
        self.assertEqual(guest.nationality_id, self.country_pt)
        self.assertEqual(guest.document_type, self.id_category)
        self.assertEqual(guest.document_number, "AB123")
        self.assertEqual(guest.document_country_id, self.country_pt)
        self.assertEqual(guest.country_id, self.country_es)
        self.assertEqual(guest.state_id, state)
        self.assertEqual(guest.city, "Madrid")
        self.assertEqual(guest.street, "Main 1")
        self.assertEqual(guest.zip, "28001")
        self.assertEqual(guest.origin_input_data, "wizard")

    def test_null_clears_relational_fields(self):
        self.guest.write(
            {"nationality_id": self.country_pt.id, "document_type": self.id_category.id}
        )
        response = self._patch({"nationality": None, "documentType": None})
        self.assertEqual(
            response.status_code, status.HTTP_204_NO_CONTENT, response.text
        )
        self.assertFalse(self.guest.nationality_id)
        self.assertFalse(self.guest.document_type)

    def test_unknown_country_is_422(self):
        for field in ("nationality", "documentCountry", "country"):
            response = self._patch({"firstname": "Ann", field: 999_999_999})
            self._assert_problem(response, "/errors/unknown-country", field)
        self.assertFalse(self.guest.firstname)

    def test_unknown_document_type_is_422(self):
        response = self._patch({"documentType": 999_999_999})
        self._assert_problem(response, "/errors/unknown-document-type", "documentType")

    def test_unknown_state_is_422(self):
        response = self._patch({"country": self.country_es.id, "state": 999_999_999})
        self._assert_problem(response, "/errors/unknown-country-state", "state")

    def test_state_of_another_country_is_422(self):
        state = self.env["res.country.state"].create(
            {"name": "Test region", "code": "TRG", "country_id": self.country_fr.id}
        )
        response = self._patch({"country": self.country_pt.id, "state": state.id})
        self._assert_problem(response, "/errors/unknown-country-state", "state")

    def test_null_clears_the_state(self):
        state = self.env["res.country.state"].search(
            [("country_id", "=", self.country_es.id)], limit=1
        )
        self.guest.write({"country_id": self.country_es.id, "state_id": state.id})
        response = self._patch({"state": None})
        self.assertEqual(
            response.status_code, status.HTTP_204_NO_CONTENT, response.text
        )
        self.assertFalse(self.guest.state_id)

    def test_changing_the_country_drops_a_state_of_the_old_one(self):
        state = self.env["res.country.state"].create(
            {"name": "Test region", "code": "TRG", "country_id": self.country_fr.id}
        )
        self.guest.write({"country_id": self.country_fr.id, "state_id": state.id})
        response = self._patch({"country": self.country_pt.id})
        self.assertEqual(
            response.status_code, status.HTTP_204_NO_CONTENT, response.text
        )
        self.assertEqual(self.guest.country_id, self.country_pt)
        self.assertFalse(self.guest.state_id)

    def test_signature_is_stored(self):
        response = self._patch({"signature": _png_base64()})
        self.assertEqual(
            response.status_code, status.HTTP_204_NO_CONTENT, response.text
        )
        self.assertTrue(self.guest.signature)
        response = self._patch({"signature": None})
        self.assertEqual(
            response.status_code, status.HTTP_204_NO_CONTENT, response.text
        )
        self.assertFalse(self.guest.signature)

    def test_invalid_signature_is_422(self):
        response = self._patch({"signature": "not base64 !!"})
        self._assert_problem(response, "/errors/invalid-signature", "signature")

    def test_signature_that_is_not_an_image_is_422(self):
        response = self._patch({"signature": base64.b64encode(b"hello").decode()})
        self._assert_problem(response, "/errors/guest-invalid")

    def test_state_is_recomputed_and_the_guest_is_never_boarded(self):
        self.assertEqual(self.guest.state, "dummy")
        with (
            mock.patch.object(PmsCheckinPartner, "action_on_board") as on_board,
            mock.patch.object(
                PmsCheckinPartner,
                "_checkin_mandatory_fields",
                return_value=MANDATORY_FIELDS,
            ),
        ):
            response = self._patch({"firstname": "Ann"})
            self.assertEqual(
                response.status_code, status.HTTP_204_NO_CONTENT, response.text
            )
            self.assertEqual(self.guest.state, "draft")
            response = self._patch(
                {
                    "lastname": "Lee",
                    "gender": "female",
                    "birthdate": "1990-05-17",
                    "nationality": self.country_pt.id,
                    "documentType": self.id_category.id,
                    "documentNumber": "AB123",
                    "documentCountry": self.country_pt.id,
                    "country": self.country_pt.id,
                    "city": "Lisbon",
                    "street": "Rua 1",
                    "zipCode": "1000",
                }
            )
            self.assertEqual(
                response.status_code, status.HTTP_204_NO_CONTENT, response.text
            )
            on_board.assert_not_called()
        self.assertEqual(self.guest.state, "precheckin")

    def test_validation_error_is_422_and_nothing_is_written(self):
        spanish_only = self.env["res.partner.id_category"].create(
            {
                "name": "Spanish only",
                "code": "SPN",
                "country_ids": [(6, 0, [self.country_es.id])],
            }
        )
        response = self._patch(
            {
                "firstname": "Ann",
                "documentType": spanish_only.id,
                "documentCountry": self.country_pt.id,
            }
        )
        self._assert_problem(response, "/errors/guest-invalid")
        self.assertEqual(response.json()["detail"], "The guest data is not valid.")
        self.assertFalse(self.guest.document_type)

    def test_unsupported_fields_are_rejected(self):
        for key in ("acceptedTerms", "acceptedHouseRules", "marketingConsent"):
            response = self._patch({key: True})
            self.assertEqual(
                response.status_code,
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                response.text,
            )

    def test_invalid_gender_is_422(self):
        response = self._patch({"gender": "robot"})
        self.assertEqual(
            response.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, response.text
        )

    def test_partner_of_another_folio_returns_404(self):
        other_folio = self._create_folio()
        self._create_reservation(other_folio, self.room2, adults=1)
        response = self._patch({"firstname": "Ann"}, folio=other_folio)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND, response.text)
        self.assertEqual(response.json()["detail"], "guest not found")
        self.assertFalse(self.guest.firstname)

    def test_other_property_user_gets_404(self):
        self._create_other_property_user(same_company=True)
        with self._create_test_client() as test_client:
            self._login_other_user(test_client)
            response = test_client.patch(
                self._base_url(checkin_partner=self.guest), json={"firstname": "Ann"}
            )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND, response.text)
        self.assertFalse(self.guest.firstname)

    def test_done_and_cancelled_partners_are_read_only(self):
        self.guest.write({"firstname": "Ann"})
        for state in ("done", "cancel"):
            self.guest.state = state
            for payload in ({"firstname": "Bob"}, {}):
                response = self._patch(payload)
                self.assertEqual(
                    response.status_code, status.HTTP_409_CONFLICT, response.text
                )
                self.assertEqual(response.json()["type"], "/errors/guest-read-only")
                self.assertEqual(self.guest.firstname, "Ann")
                self.assertFalse(self.guest.origin_input_data)

    def test_cancelled_reservation_makes_its_partners_read_only(self):
        self.reservation.action_cancel()
        response = self._patch({"firstname": "Bob"})
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT, response.text)

    def test_oversize_signature_is_422(self):
        response = self._patch({"signature": "A" * 500_001})
        self._assert_problem(response, "/errors/image-too-large", "signature")
        self.assertEqual(response.json()["maxLength"], 500_000)
        self.assertLess(len(response.text), 1_000)
        self.assertFalse(self.guest.signature)

    def test_signature_at_the_limit_is_not_too_large(self):
        response = self._patch({"signature": "A" * 500_000})
        self._assert_problem(response, "/errors/guest-invalid")

    def test_responsible_is_stored_read_back_and_cleared(self):
        responsible, minor = self.checkin_partners
        response = self._patch(
            {"responsibleCheckinPartnerId": responsible.id}, checkin_partner=minor
        )
        self.assertEqual(
            response.status_code, status.HTTP_204_NO_CONTENT, response.text
        )
        self.assertEqual(self._responsible(minor), responsible)
        # The responsible adult is left untouched.
        self.assertFalse(self._responsible(responsible))
        with self._create_test_client() as test_client:
            self._login(test_client)
            detail = test_client.get(self._base_url(checkin_partner=minor))
        self.assertEqual(detail.status_code, status.HTTP_200_OK, detail.text)
        self.assertEqual(detail.json()["responsibleCheckinPartnerId"], responsible.id)
        response = self._patch(
            {"responsibleCheckinPartnerId": None}, checkin_partner=minor
        )
        self.assertEqual(
            response.status_code, status.HTTP_204_NO_CONTENT, response.text
        )
        self.assertFalse(self._responsible(minor))

    def test_responsible_may_be_a_guest_of_another_room_of_the_folio(self):
        reservation2 = self._create_reservation(self.folio, self.room2, adults=1)
        responsible = reservation2.checkin_partner_ids
        response = self._patch({"responsibleCheckinPartnerId": responsible.id})
        self.assertEqual(
            response.status_code, status.HTTP_204_NO_CONTENT, response.text
        )
        self.assertEqual(self._responsible(self.guest), responsible)

    def test_responsible_of_another_folio_is_422(self):
        other_folio = self._create_folio()
        other = self._create_reservation(other_folio, self.room2, adults=1)
        response = self._patch(
            {"responsibleCheckinPartnerId": other.checkin_partner_ids.id}
        )
        self._assert_problem(
            response, "/errors/unknown-responsible", "responsibleCheckinPartnerId"
        )
        self.assertEqual(
            response.json()["detail"],
            "The responsible must be another guest of the same folio.",
        )
        self.assertFalse(self._responsible(self.guest))

    def test_the_guest_cannot_be_its_own_responsible(self):
        response = self._patch({"responsibleCheckinPartnerId": self.guest.id})
        self._assert_problem(
            response, "/errors/unknown-responsible", "responsibleCheckinPartnerId"
        )
        self.assertFalse(self._responsible(self.guest))

    def test_non_numeric_responsible_is_422(self):
        response = self._patch({"responsibleCheckinPartnerId": "abc"})
        self.assertEqual(
            response.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY, response.text
        )
        self.assertFalse(self._responsible(self.guest))

    def test_the_responsible_has_a_generic_field_by_default(self):
        """Without a localization of its own, the responsible adult is kept in a
        field of pms_fastapi."""
        helper = self.env["pms_api_checkin.checkin_router.helper"].new()
        self.assertEqual(
            PmsApiCheckinRouterHelper._responsible_field(helper),
            "responsible_checkin_partner_id",
        )
        field = self.env["pms.checkin.partner"]._fields[
            "responsible_checkin_partner_id"
        ]
        self.assertEqual(field.type, "many2one")
        self.assertEqual(field.comodel_name, "pms.checkin.partner")
        self.assertTrue(field.store)


class TestCheckinUpdateDocumentLink(CommonTestCheckin):
    """Through the API, a guest is only linked by its document to a contact the
    hotel of the folio may use: never to a contact of another company, of other
    properties or of a staff member, whose data it would show and change."""

    def _patch_document(self, number):
        url = self._base_url(checkin_partner=self.guest)
        with self._create_test_client() as test_client:
            self._login(test_client)
            return test_client.patch(
                url,
                json={
                    "firstname": "Ann",
                    "lastname": "Lee",
                    "documentType": self.id_category.id,
                    "documentNumber": number,
                    "documentCountry": self.country_pt.id,
                },
            )

    def _document_of(self, partner, number):
        self.env["res.partner.id_number"].create(
            {
                "partner_id": partner.id,
                "category_id": self.id_category.id,
                "name": number,
            }
        )
        return partner

    def _known_contact(self, number, **vals):
        partner = self.env["res.partner"].create(
            dict({"name": "Known Guest", "email": "known@example.org"}, **vals)
        )
        return self._document_of(partner, number)

    def _assert_not_linked(self, response, known):
        self.assertEqual(
            response.status_code, status.HTTP_204_NO_CONTENT, response.text
        )
        self.assertNotEqual(self.guest.partner_id, known)
        self.assertNotEqual(self.guest.email, known.email)

    def test_contact_of_the_hotel_is_linked(self):
        known = self._known_contact("SHARED1")
        response = self._patch_document("SHARED1")
        self.assertEqual(
            response.status_code, status.HTTP_204_NO_CONTENT, response.text
        )
        self.assertEqual(self.guest.partner_id, known)

    def test_contact_of_another_company_is_not_linked(self):
        other_company = self.env["res.company"].create({"name": "Other Company"})
        known = self._known_contact("OTHER1", company_id=other_company.id)
        self._assert_not_linked(self._patch_document("OTHER1"), known)
        self.assertEqual(known.name, "Known Guest")

    def test_contact_of_other_properties_is_not_linked(self):
        other_property = self.env["pms.property"].create(
            {
                "name": "Other Property",
                "company_id": self.test_company.id,
                "default_pricelist_id": self.test_pricelist.id,
            }
        )
        known = self._known_contact(
            "OTHER2", pms_property_ids=[(6, 0, other_property.ids)]
        )
        self._assert_not_linked(self._patch_document("OTHER2"), known)

    def test_contact_of_a_staff_member_is_not_linked(self):
        staff = self.env["res.users"].create(
            {
                "name": "Staff Member",
                "login": "staff.member@example.org",
                "email": "staff.member@example.org",
            }
        )
        known = self._document_of(staff.partner_id, "STAFF1")
        self._assert_not_linked(self._patch_document("STAFF1"), known)

    def test_contact_of_a_portal_user_is_not_linked(self):
        # API and portal accounts are share users: their contact is not linked
        # either, or the guest's data would rewrite that account's email
        portal = self.env["res.users"].create(
            {
                "name": "Portal Account",
                "login": "portal.account@example.org",
                "email": "portal.account@example.org",
                "group_ids": [(6, 0, [self.env.ref("base.group_portal").id])],
            }
        )
        known = self._document_of(portal.partner_id, "PORTAL1")
        self._assert_not_linked(self._patch_document("PORTAL1"), known)
        self.assertEqual(portal.partner_id.email, "portal.account@example.org")
