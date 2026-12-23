import datetime
from unittest.mock import patch

from fastapi import status
from fastapi.responses import Response

from odoo import fields
from odoo.exceptions import AccessDenied

from odoo.addons.pms_fastapi.schemas.pms_folio import FolioSearch
from odoo.addons.pms_fastapi.tests.common import CommonTestCheckin, CommonTestPmsApi


class TestFoliosEndpoints(CommonTestPmsApi):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.room_type_class = cls.env["pms.room.type.class"].create(
            {
                "name": "Standard",
                "default_code": "STD",
            }
        )
        cls.room_type = cls.env["pms.room.type"].create(
            {
                "pms_property_ids": [cls.test_property.id],
                "name": "Double Test",
                "default_code": "DBL_Test",
                "class_id": cls.room_type_class.id,
            }
        )
        cls.room1 = cls.env["pms.room"].create(
            {
                "pms_property_id": cls.test_property.id,
                "name": "101",
                "room_type_id": cls.room_type.id,
                "capacity": 2,
            }
        )
        cls.room2 = cls.env["pms.room"].create(
            {
                "pms_property_id": cls.test_property.id,
                "name": "102",
                "room_type_id": cls.room_type.id,
                "capacity": 2,
            }
        )
        cls.partner = cls.env["res.partner"].create(
            {
                "firstname": "John",
                "lastname": "Doe",
                "email": "john@example.com",
                "birthdate_date": "1990-01-01",
                "gender": "male",
            }
        )
        cls.sale_channel = cls.env["pms.sale.channel"].create(
            {"name": "Direct Test", "channel_type": "direct"}
        )

    def _create_folio_with_reservation(
        self, checkin=None, checkout=None, adults=1, partner=None
    ):
        today = fields.date.today()
        checkin = checkin or today
        checkout = checkout or (today + datetime.timedelta(days=2))
        partner = partner or self.partner
        nights = (checkout - checkin).days
        folio = self.env["pms.folio"].create(
            {
                "pms_property_id": self.test_property.id,
                "partner_name": partner.name,
                "partner_id": partner.id,
            }
        )
        self.env["pms.reservation"].create(
            {
                "folio_id": folio.id,
                "room_type_id": self.room_type.id,
                "partner_id": partner.id,
                "adults": adults,
                "sale_channel_origin_id": self.sale_channel.id,
                "reservation_line_ids": [
                    (
                        0,
                        False,
                        {"date": checkin + datetime.timedelta(days=i)},
                    )
                    for i in range(nights)
                ],
            }
        )
        return folio

    def _get_folio_ids(self, test_client, extra_params=""):
        response = test_client.get(
            f"/folios?pmsPropertyId={self.test_property.id}{extra_params}"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        return [f["id"] for f in response.json()["items"]]

    # ---------------------------------------------------------------
    # Basic endpoint
    # ---------------------------------------------------------------
    def test_folios_get(self):
        with self._create_test_client() as test_client:
            self._login(test_client)
            response = test_client.get("/folios")
            self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
            self.assertIn("count", response.json())
            self.assertIn("items", response.json())

    # ---------------------------------------------------------------
    # Filter: checkinFrom / checkinTo
    # ---------------------------------------------------------------
    def test_filter_checkin_same_date(self):
        """checkinFrom == checkinTo should match folios checking in that exact day"""
        today = fields.date.today()
        target = today + datetime.timedelta(days=40)
        folio = self._create_folio_with_reservation(
            checkin=target, checkout=target + datetime.timedelta(days=1)
        )
        with self._create_test_client() as test_client:
            self._login(test_client)
            folio_ids = self._get_folio_ids(
                test_client,
                f"&checkinFrom={target}&checkinTo={target}",
            )
            self.assertIn(folio.id, folio_ids)

    def test_filter_checkin_only_from_does_not_filter(self):
        """checkinFrom without checkinTo should not apply the filter"""
        self._create_folio_with_reservation()
        with self._create_test_client() as test_client:
            self._login(test_client)
            all_ids = self._get_folio_ids(test_client)
            partial_ids = self._get_folio_ids(
                test_client,
                f"&checkinFrom={fields.date.today()}",
            )
            self.assertEqual(len(all_ids), len(partial_ids))

    # ---------------------------------------------------------------
    # Filter: checkoutFrom / checkoutTo
    # ---------------------------------------------------------------
    def test_filter_checkout_same_date(self):
        today = fields.date.today()
        checkin = today + datetime.timedelta(days=45)
        checkout = checkin + datetime.timedelta(days=1)
        folio = self._create_folio_with_reservation(checkin=checkin, checkout=checkout)
        with self._create_test_client() as test_client:
            self._login(test_client)
            folio_ids = self._get_folio_ids(
                test_client,
                f"&checkoutFrom={checkout}&checkoutTo={checkout}",
            )
            self.assertIn(folio.id, folio_ids)

    def test_filter_checkout_only_from_does_not_filter(self):
        self._create_folio_with_reservation()
        with self._create_test_client() as test_client:
            self._login(test_client)
            all_ids = self._get_folio_ids(test_client)
            partial_ids = self._get_folio_ids(
                test_client,
                f"&checkoutFrom={fields.date.today()}",
            )
            self.assertEqual(len(all_ids), len(partial_ids))

    # ---------------------------------------------------------------
    # Filter: preCheckinState
    # ---------------------------------------------------------------
    def test_filter_precheckin_pending_matches_dummy(self):
        """pending = dummy (no data at all)"""
        folio = self._create_folio_with_reservation(adults=1)
        cp = folio.reservation_ids[0].checkin_partner_ids[0]
        self.assertEqual(cp.state, "dummy")
        with self._create_test_client() as test_client:
            self._login(test_client)
            folio_ids = self._get_folio_ids(test_client, "&preCheckinState=pending")
            self.assertIn(folio.id, folio_ids)

    def test_filter_precheckin_partial_matches_draft(self):
        """partial = draft (some data filled)"""
        folio = self._create_folio_with_reservation(adults=1)
        cp = folio.reservation_ids[0].checkin_partner_ids[0]
        if not cp._checkin_mandatory_fields():
            self.skipTest("No checkin field is mandatory without a localization")
        cp.write({"firstname": "Jane"})
        self.assertEqual(cp.state, "draft")
        with self._create_test_client() as test_client:
            self._login(test_client)
            folio_ids = self._get_folio_ids(test_client, "&preCheckinState=partial")
            self.assertIn(folio.id, folio_ids)

    def test_filter_precheckin_pending_excludes_draft(self):
        """pending should NOT match folios whose only checkins are draft"""
        folio = self._create_folio_with_reservation(adults=1)
        cp = folio.reservation_ids[0].checkin_partner_ids[0]
        if not cp._checkin_mandatory_fields():
            self.skipTest("No checkin field is mandatory without a localization")
        cp.write({"firstname": "Jane"})
        self.assertEqual(cp.state, "draft")
        with self._create_test_client() as test_client:
            self._login(test_client)
            folio_ids = self._get_folio_ids(test_client, "&preCheckinState=pending")
            self.assertNotIn(folio.id, folio_ids)

    def test_filter_precheckin_partial_excludes_dummy(self):
        """partial should NOT match folios whose only checkins are dummy"""
        folio = self._create_folio_with_reservation(adults=1)
        cp = folio.reservation_ids[0].checkin_partner_ids[0]
        self.assertEqual(cp.state, "dummy")
        with self._create_test_client() as test_client:
            self._login(test_client)
            folio_ids = self._get_folio_ids(test_client, "&preCheckinState=partial")
            self.assertNotIn(folio.id, folio_ids)

    # ---------------------------------------------------------------
    # Filter: invoiceState
    # ---------------------------------------------------------------
    def test_filter_invoice_state_to_invoice(self):
        """A confirmed folio (to_invoice) should appear with toInvoice"""
        folio = self._create_folio_with_reservation()
        self.assertIn(folio.invoice_status, ("to_invoice", "to_confirm"))
        with self._create_test_client() as test_client:
            self._login(test_client)
            folio_ids = self._get_folio_ids(test_client, "&invoiceState=toInvoice")
            self.assertIn(folio.id, folio_ids)

    def test_filter_invoice_state_invoiced_excludes_to_invoice(self):
        """A to_invoice folio should NOT appear with invoiceState=invoiced"""
        folio = self._create_folio_with_reservation()
        self.assertIn(folio.invoice_status, ("to_invoice", "to_confirm"))
        with self._create_test_client() as test_client:
            self._login(test_client)
            folio_ids = self._get_folio_ids(test_client, "&invoiceState=invoiced")
            self.assertNotIn(folio.id, folio_ids)

    # ---------------------------------------------------------------
    # Filters combined
    # ---------------------------------------------------------------
    def test_filter_combined_checkin_and_precheckin(self):
        today = fields.date.today()
        target = today + datetime.timedelta(days=30)
        folio = self._create_folio_with_reservation(
            checkin=target,
            checkout=target + datetime.timedelta(days=1),
            adults=1,
        )
        with self._create_test_client() as test_client:
            self._login(test_client)
            folio_ids = self._get_folio_ids(
                test_client,
                f"&checkinFrom={target}&checkinTo={target}&preCheckinState=pending",
            )
            self.assertIn(folio.id, folio_ids)

    def test_filter_combined_checkin_and_precheckin_mismatch(self):
        """Checkin matches but preCheckinState doesn't → excluded"""
        today = fields.date.today()
        target = today + datetime.timedelta(days=31)
        folio = self._create_folio_with_reservation(
            checkin=target,
            checkout=target + datetime.timedelta(days=1),
            adults=1,
        )
        cp = folio.reservation_ids[0].checkin_partner_ids[0]
        if not cp._checkin_mandatory_fields():
            self.skipTest("No checkin field is mandatory without a localization")
        cp.write({"firstname": "Jane"})
        self.assertEqual(cp.state, "draft")
        with self._create_test_client() as test_client:
            self._login(test_client)
            folio_ids = self._get_folio_ids(
                test_client,
                f"&checkinFrom={target}&checkinTo={target}&preCheckinState=pending",
            )
            self.assertNotIn(folio.id, folio_ids)


class TestFolioAccessScope(CommonTestCheckin):
    def _assert_not_found(self, same_company):
        self._create_other_property_user(same_company=same_company)
        with self._create_test_client() as test_client:
            self._login_other_user(test_client)
            for suffix in ("", "/sale-lines", "/down-payment-invoices", "/contacts"):
                response = test_client.get(f"/folios/{self.folio.id}{suffix}")
                self.assertEqual(
                    response.status_code, status.HTTP_404_NOT_FOUND, response.text
                )
                self.assertEqual(response.json()["detail"], "folio not found")

    def test_folio_of_another_company_is_not_found(self):
        self._assert_not_found(same_company=False)

    def test_folio_of_another_property_of_the_company_is_not_found(self):
        self._assert_not_found(same_company=True)

    # ---------------------------------------------------------------
    # Property scope of reports, counts and listings: the test user only
    # has access to test_property; the other property belongs to another
    # user of the same company.
    # ---------------------------------------------------------------
    def _create_other_property_folio(self):
        other_user = self._create_other_property_user(same_company=True)
        other_property = other_user.pms_property_ids
        other_folio = self.env["pms.folio"].create(
            {
                "pms_property_id": other_property.id,
                "partner_name": "Other property customer",
            }
        )
        return other_property, other_folio

    def _patch_folio_report(self):
        helper_class = type(self.env["pms_api_folio.folio_router.helper"])
        return patch.object(
            helper_class,
            "_render_folio_xlsx",
            return_value=Response(content=b"xlsx"),
        )

    def test_folio_report_ids_of_another_property_are_refused(self):
        _other_property, other_folio = self._create_other_property_folio()
        with self._patch_folio_report() as render:
            with self._create_test_client(raise_server_exceptions=False) as test_client:
                self._login(test_client)
                response = test_client.post(
                    f"/folios/report?format=xlsx&ids={self.folio.id}"
                    f"&ids={other_folio.id}"
                )
                self.assertEqual(
                    response.status_code, status.HTTP_403_FORBIDDEN, response.text
                )
                self.assertEqual(response.json(), {"detail": "AccessError"})
                render.assert_not_called()
                response = test_client.post(
                    f"/folios/report?format=xlsx&ids={self.folio.id}"
                )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertEqual(render.call_args[0][0], self.folio)

    def test_folio_report_filters_of_another_property_are_refused(self):
        other_property, _other_folio = self._create_other_property_folio()
        with self._patch_folio_report() as render:
            with self._create_test_client(raise_server_exceptions=False) as test_client:
                self._login(test_client)
                response = test_client.post(
                    f"/folios/report?format=xlsx&pmsPropertyId={other_property.id}"
                )
                self.assertEqual(
                    response.status_code, status.HTTP_403_FORBIDDEN, response.text
                )
                render.assert_not_called()
                response = test_client.post(
                    f"/folios/report?format=xlsx&pmsPropertyId={self.test_property.id}"
                )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertIn(self.folio, render.call_args[0][0])

    def test_folio_report_without_property_filter_keeps_own_properties(self):
        _other_property, other_folio = self._create_other_property_folio()
        with self._patch_folio_report() as render:
            with self._create_test_client(raise_server_exceptions=False) as test_client:
                self._login(test_client)
                response = test_client.post(
                    f"/folios/report?format=xlsx&name={other_folio.name}"
                )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertNotIn(other_folio, render.call_args[0][0])

    def test_folio_count_of_another_property_is_refused(self):
        other_property, _other_folio = self._create_other_property_folio()
        with self._create_test_client(raise_server_exceptions=False) as test_client:
            self._login(test_client)
            response = test_client.get(
                f"/folios/count?pmsPropertyId={other_property.id}"
            )
            self.assertEqual(
                response.status_code, status.HTTP_403_FORBIDDEN, response.text
            )
            response = test_client.get(
                f"/folios/count?pmsPropertyId={self.test_property.id}"
            )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertGreaterEqual(response.json()["foliosCount"], 1)

    def test_folio_list_of_another_property_is_refused_on_empty_page(self):
        other_property, _other_folio = self._create_other_property_folio()
        with self._create_test_client(raise_server_exceptions=False) as test_client:
            self._login(test_client)
            response = test_client.get(
                f"/folios?pmsPropertyId={other_property.id}&page=1000"
            )
            self.assertEqual(
                response.status_code, status.HTTP_403_FORBIDDEN, response.text
            )
            response = test_client.get(
                f"/folios?pmsPropertyId={self.test_property.id}&page=1000"
            )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertGreaterEqual(response.json()["count"], 1)
        self.assertEqual(response.json()["items"], [])

    def test_folio_helper_refuses_another_property_before_counting(self):
        """The helper methods shared with other folio listings and counts
        (e.g. the folios pending closure) refuse another property."""
        other_property, _other_folio = self._create_other_property_folio()
        helper = (
            self.env["pms_api_folio.folio_router.helper"]
            .with_user(self.test_user)
            .new()
        )
        with self.assertRaises(AccessDenied):
            helper.count(FolioSearch(pmsPropertyId=other_property.id))
        folios_count, _reservations_count = helper.count(
            FolioSearch(pmsPropertyId=self.test_property.id)
        )
        self.assertGreaterEqual(folios_count, 1)
