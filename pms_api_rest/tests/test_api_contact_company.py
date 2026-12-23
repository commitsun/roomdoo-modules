# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo.exceptions import AccessDenied, MissingError
from odoo.tests import tagged

from odoo.addons.base_rest.controllers.main import _PseudoCollection
from odoo.addons.component.core import WorkContext
from odoo.addons.pms.tests.common import TestPms


@tagged("post_install", "-at_install")
class TestApiContactCompany(TestPms):
    """Contacts without a company are shared by the whole instance; a contact
    of a company is only reached by the users of that company, whether it is
    written by id or looked up by its tax or document number. Number lookups
    find whole numbers only."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(user=cls.env["res.users"].browse(1))
        cls.company2 = cls.env["res.company"].create({"name": "Contact company 2"})
        cls.env.user.write(
            {"company_ids": [(4, cls.company1.id), (3, cls.company2.id)]}
        )
        Partner = cls.env["res.partner"]
        cls.shared = Partner.create({"name": "Shared contact", "vat": "ESA12345674"})
        cls.own = Partner.create(
            {
                "name": "Own company contact",
                "company_id": cls.company1.id,
                "vat": "ESA87654323",
            }
        )
        cls.foreign = Partner.create(
            {
                "name": "Other company contact",
                "company_id": cls.company2.id,
                "vat": "ESB12345674",
            }
        )
        cls.category = cls.env["res.partner.id_category"].create(
            {"name": "Contact company document", "code": "CCD"}
        )

    def _service(self, usage="partners"):
        collection = _PseudoCollection("pms.services", self.env)
        work = WorkContext(
            model_name="rest.service.registration", collection=collection
        )
        return work.component(usage=usage)

    def _info(self, **values):
        return self.env.datamodels["pms.partner.info"](**values)

    def _id_number(self, partner, number):
        return self.env["res.partner.id_number"].create(
            {
                "name": number,
                "category_id": self.category.id,
                "partner_id": partner.id,
            }
        )

    def _lookup_document(self, number):
        return self._service().get_checkin_partner_by_partner_doc_number(
            self.category.id, number
        )

    # PATCH /api/partners/p/{id}, /activate and /deactivate

    def test_a_contact_of_another_company_cannot_be_written(self):
        service = self._service()
        with self.assertRaises(AccessDenied):
            service.write_partner(self.foreign.id, self._info(comment="Changed"))
        with self.assertRaises(AccessDenied):
            service.deactivate_partner(self.foreign.id)
        self.assertTrue(self.foreign.active)
        self.assertFalse(self.foreign.comment)
        self.foreign.active = False
        with self.assertRaises(AccessDenied):
            service.activate_partner(self.foreign.id)
        self.assertFalse(self.foreign.active)

    def test_shared_and_own_company_contacts_are_written_as_before(self):
        service = self._service()
        for partner in (self.shared, self.own):
            with self.subTest(partner=partner.name):
                service.write_partner(partner.id, self._info(comment="Changed"))
                self.assertIn("Changed", partner.comment)
                service.deactivate_partner(partner.id)
                self.assertFalse(partner.active)
                service.activate_partner(partner.id)
                self.assertTrue(partner.active)

    def test_deactivating_an_unknown_contact_is_not_found(self):
        missing_id = self.env["res.partner"].search([], order="id desc", limit=1).id
        with self.assertRaises(MissingError):
            self._service().deactivate_partner(missing_id + 1000)

    # GET /api/partners/vat_number/{vat}/

    def test_a_whole_tax_number_is_found_with_or_without_its_prefix(self):
        service = self._service()
        for term in ("A12345674", "a12345674", "ESA12345674", "A-12345674"):
            with self.subTest(term=term):
                self.assertEqual(
                    service.get_partner_by_vat_number(term).id, self.shared.id
                )
        self.assertEqual(service.get_partner_by_vat_number("A87654323").id, self.own.id)

    def test_part_of_a_tax_number_finds_nobody(self):
        service = self._service()
        for term in ("A1234567", "12345674", "SA12345674", "2A12345674"):
            with self.subTest(term=term):
                self.assertFalse(service.get_partner_by_vat_number(term).id)

    def test_a_number_behind_digits_is_not_taken_for_a_prefix(self):
        self.env["res.partner"].create({"name": "Digits holder", "vat": "9912345678Z"})
        self.assertFalse(self._service().get_partner_by_vat_number("12345678Z").id)

    def test_a_number_stored_with_separators_is_found_as_typed(self):
        self.env.cr.execute(
            "UPDATE res_partner SET vat = %s WHERE id = %s",
            ("ESC-1234567-4", self.shared.id),
        )
        self.shared.invalidate_recordset(["vat"])
        found = self._service().get_partner_by_vat_number("C-1234567-4")
        self.assertEqual(found.id, self.shared.id)

    def test_a_tax_number_of_another_company_is_not_found(self):
        self.assertFalse(self._service().get_partner_by_vat_number("B12345674").id)

    # GET /api/partners/{documentType}/{documentNumber}

    def test_a_document_of_another_company_is_not_found(self):
        self._id_number(self.foreign, "X1234567T")
        self.assertEqual(self._lookup_document("X1234567T"), [])
        # Nor through the fallback on the tax number.
        self.assertEqual(self._lookup_document("B12345674"), [])

    def test_a_shared_document_is_found_and_wins_over_a_tax_number(self):
        self._id_number(self.shared, "A87654323")
        found = self._lookup_document("A87654323")
        self.assertEqual([info.partnerId for info in found], [self.shared.id])

    def test_the_tax_number_fallback_finds_whole_numbers_only(self):
        found = self._lookup_document("A12345674")
        self.assertEqual([info.partnerId for info in found], [self.shared.id])
        self.assertEqual(self._lookup_document("A1234567"), [])
