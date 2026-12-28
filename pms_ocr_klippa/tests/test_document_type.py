from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestDocumentType(TransactionCase):
    """A document type of the issuing country does not hide a generic one with
    the subtype read by Klippa."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.pms_property = cls.env["pms.property"]
        cls.country = cls.env.ref("base.pt")
        category = cls.env["res.partner.id_category"]
        cls.generic = category.create(
            {
                "name": "Generic card",
                "code": "TST_GENERIC",
                "klippa_code": "TST",
                "klippa_subtype_code": "D",
            }
        )
        cls.local = category.create(
            {
                "name": "Local card",
                "code": "TST_LOCAL",
                "klippa_code": "TST",
                "klippa_subtype_code": "R",
                "country_ids": [(6, 0, cls.country.ids)],
            }
        )

    def test_the_subtype_chooses_the_generic_type(self):
        self.assertEqual(
            self.pms_property._get_document_type("TST", "D", self.country.id),
            self.generic,
        )

    def test_the_subtype_chooses_the_type_of_the_country(self):
        self.assertEqual(
            self.pms_property._get_document_type("TST", "R", self.country.id),
            self.local,
        )

    def test_without_subtype_the_type_of_the_country_wins(self):
        self.assertEqual(
            self.pms_property._get_document_type("TST", False, self.country.id),
            self.local,
        )
