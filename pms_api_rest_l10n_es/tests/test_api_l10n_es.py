# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""The Spanish data the legacy PMS API reports and stores, through the hooks
that pms_fastapi_legacy leaves empty without a localization."""

import datetime
from unittest.mock import patch

from odoo.tests import tagged

from odoo.addons.pms.tests.common import TestPms
from odoo.addons.pms_fastapi_legacy.schemas.pms_checkin_partner import (
    PmsCheckinPartnerInfo,
)
from odoo.addons.pms_fastapi_legacy.schemas.pms_partner import PmsPartnerInfo
from odoo.addons.pms_fastapi_legacy.tests.common import LegacySchemasMixin


@tagged("post_install", "-at_install")
class TestApiL10nEs(LegacySchemasMixin, TestPms):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(user=cls.env["res.users"].browse(1))
        cls.env.user.write(
            {
                "company_ids": [(4, cls.company1.id)],
                "pms_property_ids": [(4, cls.pms_property1.id)],
            }
        )
        cls.room_type = cls.env["pms.room.type"].create(
            {
                "pms_property_ids": [cls.pms_property1.id],
                "name": "Double l10n",
                "default_code": "DBL_ES",
                "class_id": cls.room_type_class1.id,
                "list_price": 30,
            }
        )
        cls.env["pms.room"].create(
            {
                "pms_property_id": cls.pms_property1.id,
                "name": "Room ES",
                "room_type_id": cls.room_type.id,
                "capacity": 2,
            }
        )
        cls.sale_channel = cls.env["pms.sale.channel"].create(
            {"name": "Direct l10n", "channel_type": "direct"}
        )
        cls.national_id = cls.env.ref(
            "pms_partner_identification.document_type_national_id"
        )
        cls.passport = cls.env.ref("pms_partner_identification.document_type_passport")

    def _service(self, name):
        return self.env[name]

    def _create_reservation(self):
        return self.env["pms.reservation"].create(
            {
                "pms_property_id": self.pms_property1.id,
                "checkin": datetime.date.today(),
                "checkout": datetime.date.today() + datetime.timedelta(days=2),
                "adults": 1,
                "room_type_id": self.room_type.id,
                "partner_id": self.env["res.partner"].create({"name": "Booker"}).id,
                "sale_channel_origin_id": self.sale_channel.id,
            }
        )

    # ---- property ----------------------------------------------------------

    def test_property_reports_its_ine_category(self):
        self.pms_property1.write(
            {
                "ine_category_id": self.env["pms.ine.tourism.type.category"]
                .create({"type": "H", "category": "3S"})
                .id,
                "ine_tourism_number": "H-0001",
            }
        )
        self.assertEqual(self.pms_property1._get_api_ine_category(), "3S (H)")
        self.assertTrue(self.pms_property1._can_download_api_ine_report())

        # The image URLs need an http request, which a test does not have.
        with patch(
            "odoo.addons.pms_fastapi_legacy.services.pms_property_service."
            "url_image_pms_api_rest",
            return_value="",
        ):
            properties = self._service("pms.property.service").get_properties()
        info = next(prop for prop in properties if prop.id == self.pms_property1.id)
        self.assertEqual(info.ineCategory, "3S (H)")
        self.assertTrue(info.canDownloadIneReport)

    def test_property_without_ine_category(self):
        self.pms_property1.ine_category_id = False
        self.assertEqual(self.pms_property1._get_api_ine_category(), "")
        self.assertFalse(self.pms_property1._can_download_api_ine_report())

    def test_spanish_routes_are_served_by_the_legacy_api(self):
        routes = {
            (method, route.path)
            for router in self.env["fastapi.endpoint"]._get_pms_legacy_api_routers()
            for route in router.routes
            for method in route.methods
        }
        authorization = (
            "/reservations/{reservation_id:int}/checkin-partners/"
            "{checkin_partner_id:int}/minors-authorization"
        )
        for route in (
            ("GET", "/properties/ine-report"),
            ("GET", "/properties/traveller-report"),
            ("PUT", authorization.replace("/reservations/", "/reservations/p/")),
            ("GET", authorization),
            ("DELETE", authorization),
        ):
            self.assertIn(route, routes)

    # ---- contacts ----------------------------------------------------------

    def test_contact_without_vat_reports_its_aeat_document(self):
        partner = self.env["res.partner"].create(
            {
                "name": "Foreign Guest",
                "aeat_identification_type": "03",
                "aeat_identification": "P1234567",
            }
        )
        self.assertEqual(
            partner._get_api_fiscal_document_values(),
            {"vatNumber": "P1234567", "vatDocumentType": "03"},
        )

    def test_contact_with_vat_reports_its_vat(self):
        partner = self.env["res.partner"].create(
            {
                "name": "Company",
                "vat": "ESA12345674",
                "aeat_identification_type": "03",
                "aeat_identification": "P1234567",
            }
        )
        self.assertEqual(
            partner._get_api_fiscal_document_values(),
            {"vatNumber": "ESA12345674", "vatDocumentType": "02"},
        )

    def test_contact_is_found_by_its_aeat_document(self):
        partner = self.env["res.partner"].create(
            {
                "name": "Found Guest",
                "aeat_identification_type": "03",
                "aeat_identification": "P7654321",
            }
        )
        self.assertIn(
            "aeat_identification",
            self.env["res.partner"]._get_api_vat_search_fields(),
        )
        found = self._service("pms.partner.service").get_partner_by_vat_number(
            "P7654321"
        )
        self.assertEqual(found.id, partner.id)
        self.assertEqual(found.vatDocumentType, "03")

    def test_document_other_than_vat_is_stored_as_aeat_identification(self):
        service = self._service("pms.partner.service")
        info = PmsPartnerInfo(vatNumber="P1111111", vatDocumentType="03")
        self.assertEqual(
            service._get_partner_fiscal_document_vals(info),
            {"aeat_identification_type": "03", "aeat_identification": "P1111111"},
        )
        info = PmsPartnerInfo(vatNumber="ESA12345674", vatDocumentType="02")
        self.assertEqual(
            service._get_partner_fiscal_document_vals(info), {"vat": "ESA12345674"}
        )

    def test_aeat_identity_is_protected_on_the_various_contact(self):
        protected = self.env["res.partner"]._get_various_partner_protected_fields()
        self.assertIn("aeat_identification", protected)
        self.assertIn("vat", protected)

    # ---- guests and identity documents -------------------------------------

    def test_support_number_of_identity_documents(self):
        partner = self.env["res.partner"].create({"name": "Doc Owner"})
        id_number = self.env["res.partner.id_number"].create(
            {
                "partner_id": partner.id,
                "category_id": self.passport.id,
                "name": "PA0000001",
                "support_number": "SUP001",
            }
        )
        self.assertEqual(id_number._get_api_support_number(), "SUP001")
        self.assertFalse(
            self.env["res.partner.id_number"].browse()._get_api_support_number()
        )

    def test_guest_support_number_is_reported_and_written(self):
        reservation = self._create_reservation()
        checkin_partner = reservation.checkin_partner_ids[0]
        service = self._service("pms.reservation.service")
        info = PmsCheckinPartnerInfo(
            firstname="Ana", lastname="Pérez", documentSupportNumber="SUP002"
        )
        vals = service.mapping_checkin_partner_values(info)
        self.assertEqual(vals["support_number"], "SUP002")

        checkin_partner.support_number = "SUP003"
        guests = service.get_checkin_partners(reservation.id)
        self.assertEqual(guests[0].documentSupportNumber, "SUP003")
