from odoo.exceptions import ValidationError

from odoo.addons.base.tests.common import BaseCommon


class TestPms(BaseCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.partner_1 = cls.env["res.partner"].create(
            {
                "name": "Partner 1",
            }
        )
        cls.partner_2 = cls.env["res.partner"].create(
            {
                "name": "Partner 2",
            }
        )

    def test_unique_vat_country_code(self):
        """
        Check the constraints with a partner with country code in VAT and another
        partner trying to use the same VAT without country code but with same country.
        """
        self.partner_1.with_context(test_vat=True).write({"vat": "ES12345678Z"})
        self.partner_2.write({"country_id": self.env.ref("base.es").id})
        with self.assertRaises(ValidationError):
            self.partner_2.with_context(test_vat=True).write({"vat": "12345678Z"})

    def test_unique_vat_without_prefix_from_16(self):
        """
        In 19.0 base_vat adds the country prefix to the VAT of EU countries, but
        the contacts that come from 16.0 keep it without prefix: a new contact
        with the same VAT and country must still be rejected.
        """
        self.partner_1.write({"country_id": self.env.ref("base.es").id})
        self.partner_1.with_context(test_vat=True, no_vat_validation=True).write(
            {"vat": "12345678Z"}
        )
        self.partner_2.write({"country_id": self.env.ref("base.es").id})
        with self.assertRaises(ValidationError):
            self.partner_2.with_context(test_vat=True).write({"vat": "12345678Z"})

    def test_archive_partner_archives_id_numbers(self):
        """Archiving a partner must cascade-archive its identification documents
        so they stop reserving the uniqueness namespace."""
        dni_type = self.env["res.partner.id_category"].create(
            {"name": "test_dni_type", "code": "DNI"}
        )
        id_number = self.env["res.partner.id_number"].create(
            {
                "partner_id": self.partner_1.id,
                "category_id": dni_type.id,
                "name": "49572983W",
                "country_id": self.env.ref("base.es").id,
            }
        )
        self.partner_1.action_archive()
        self.assertFalse(id_number.active)

    def test_archived_partner_does_not_block(self):
        """After archiving a partner, the same document number can be created
        on another (active) partner: the cascade archived the document, so it
        no longer counts as a duplicate."""
        dni_type = self.env["res.partner.id_category"].create(
            {"name": "test_dni_type_2", "code": "DNI"}
        )
        self.env["res.partner.id_number"].create(
            {
                "partner_id": self.partner_1.id,
                "category_id": dni_type.id,
                "name": "49572983W",
                "country_id": self.env.ref("base.es").id,
            }
        )
        self.partner_1.action_archive()
        # Must not raise: the previous document was archived with its partner.
        new_id_number = self.env["res.partner.id_number"].create(
            {
                "partner_id": self.partner_2.id,
                "category_id": dni_type.id,
                "name": "49572983W",
                "country_id": self.env.ref("base.es").id,
            }
        )
        self.assertTrue(new_id_number)

    def test_unique_vat_identification_vat_type(self):
        """
        Check the constraints with a partner with a country code in VAT and
        another with a res.partner.id_number with vat type and the same number

        """
        self.partner_1.with_context(test_vat=True).write({"vat": "ES12345678Z"})
        identification_type_vat = self.env["res.partner.id_category"].create(
            {
                "name": "test_vat_type",
                "code": "VAT",
                "partner_map_field": "vat",
            }
        )
        with self.assertRaises(ValidationError):
            self.env["res.partner.id_number"].create(
                {
                    "partner_id": self.partner_2.id,
                    "category_id": identification_type_vat.id,
                    "name": "12345678Z",
                    "country_id": self.env.ref("base.es").id,
                }
            )
