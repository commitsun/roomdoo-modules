# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import base64
import io

from PIL import Image

from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import BookingEngineCase


@tagged("post_install", "-at_install")
class TestSecurity(BookingEngineCase):
    """Two companies in the database: the engine bookings and the photos of
    one are not seen from the other."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.other_company = cls.env["res.company"].create({"name": "Other company"})
        cls.other_property = cls.env["pms.property"].create(
            {
                "name": "Hotel of the other company",
                "company_id": cls.other_company.id,
                "default_pricelist_id": cls.pricelist_flexible.id,
            }
        )
        cls.second_property = cls.env["pms.property"].create(
            {
                "name": "Second hotel",
                "company_id": cls.env.company.id,
                "default_pricelist_id": cls.pricelist_flexible.id,
            }
        )
        cls.other_room_type = (
            cls.env["pms.room.type"]
            .with_company(cls.other_company)
            .create(
                {
                    "name": "Double of the other company",
                    "default_code": "OC_DBL",
                    "class_id": cls.double.class_id.id,
                    "company_id": cls.other_company.id,
                    "pms_property_ids": [(6, 0, cls.other_property.ids)],
                    "taxes_id": [(6, 0, [])],
                }
            )
        )
        cls.public_user = cls.env.ref("base.public_user")

    @staticmethod
    def _png():
        buffer = io.BytesIO()
        Image.new("RGB", (8, 8), "blue").save(buffer, "PNG")
        return base64.b64encode(buffer.getvalue())

    def _image(self, room_type, pms_property=None):
        return self.env["pms.room.type.image"].create(
            {
                "room_type_id": room_type.id,
                "pms_property_id": pms_property.id if pms_property else False,
                "image_1920": self._png(),
            }
        )

    def _booking(self, pms_property):
        folio = self.env["pms.folio"].create(
            {
                "pms_property_id": pms_property.id,
                "partner_name": "Guest",
                "sale_channel_origin_id": self.door_channel.id,
            }
        )
        return self.env["pms.booking.engine.booking"].create({"folio_id": folio.id})

    def _readable(self, user, records):
        return records.with_user(user).search([("id", "in", records.ids)])

    def test_public_photos_of_its_companies(self):
        # The double is shared by the hotels of both companies
        self.double.pms_property_ids = self.pms_property | self.other_property
        own = self._image(self.double, self.pms_property)
        common = self._image(self.double)
        other_hotel = self._image(self.double, self.other_property)
        other_common = self._image(self.other_room_type)
        other_own = self._image(self.other_room_type, self.other_property)
        images = own | common | other_hotel | other_common | other_own

        self.assertEqual(self._readable(self.public_user, images), own | common)
        # What /web/image checks before sending a photo
        with self.assertRaises(AccessError):
            other_hotel.with_user(self.public_user).check_access_rule("read")

        # A database that sells the hotels of both companies online puts its
        # public user in both
        public_of_both = self.env["res.users"].create(
            {
                "name": "Public of both companies",
                "login": "public_of_both",
                "company_id": self.env.company.id,
                "company_ids": [(6, 0, (self.env.company | self.other_company).ids)],
                "groups_id": [(6, 0, self.env.ref("base.group_public").ids)],
            }
        )
        self.assertEqual(self._readable(public_of_both, images), images)

    def _front_desk(self, login, properties):
        groups = self.env.ref("base.group_user") | self.env.ref("pms.group_pms_user")
        return self.env["res.users"].create(
            {
                "name": login,
                "login": login,
                "company_id": self.env.company.id,
                "company_ids": [(6, 0, self.env.company.ids)],
                "pms_property_ids": [(6, 0, properties.ids)],
                "groups_id": [(6, 0, groups.ids)],
            }
        )

    def test_engine_bookings_of_its_companies_and_properties(self):
        own = self._booking(self.pms_property)
        second_hotel = self._booking(self.second_property)
        other_company = self._booking(self.other_property)
        bookings = own | second_hotel | other_company

        one_hotel = self._front_desk("front_desk_one", self.pms_property)
        both_hotels = self._front_desk(
            "front_desk_both", self.pms_property | self.second_property
        )

        self.assertEqual(self._readable(one_hotel, bookings), own)
        self.assertEqual(self._readable(both_hotels, bookings), own | second_hotel)
        # Nobody anonymous reads them, whatever the company
        with self.assertRaises(AccessError):
            self._readable(self.public_user, bookings)
