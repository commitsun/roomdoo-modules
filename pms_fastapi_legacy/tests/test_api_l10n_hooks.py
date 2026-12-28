# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""The API works without any localization: the hooks for country data report
it empty, the data in the contract is ignored on write, and the endpoints that
read the property, the contacts and the guests do not need country fields.

The Spanish values of the hooks are tested in pms_api_rest_l10n_es.
"""

from unittest.mock import patch

from odoo.tests import tagged

from odoo.addons.base_rest.controllers.main import _PseudoCollection
from odoo.addons.component.core import WorkContext
from odoo.addons.pms.tests.common import TestPms


@tagged("post_install", "-at_install")
class TestApiL10nHooks(TestPms):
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
        cls.localized = (
            cls.env["ir.module.module"]
            .sudo()
            .search_count(
                [("name", "=", "pms_api_rest_l10n_es"), ("state", "=", "installed")]
            )
        )

    def _service(self, usage):
        collection = _PseudoCollection("pms.services", self.env)
        work = WorkContext(
            model_name="rest.service.registration", collection=collection
        )
        return work.component(usage=usage)

    def _skip_if_localized(self):
        if self.localized:
            self.skipTest("A localization fills the hooks")

    def test_properties_endpoint(self):
        # Without a tourism category, with or without a localization. The image
        # URLs need an http request, which a test does not have.
        with patch(
            "odoo.addons.pms_api_rest.services.pms_property_service."
            "url_image_pms_api_rest",
            return_value="",
        ):
            properties = self._service("properties").get_properties()
        info = next(prop for prop in properties if prop.id == self.pms_property1.id)
        self.assertIsNone(info.ineCategory)
        self.assertFalse(info.canDownloadIneReport)

    def test_property_hooks_are_neutral(self):
        self._skip_if_localized()
        self.assertEqual(self.pms_property1._get_api_ine_category(), "")
        self.assertFalse(self.pms_property1._can_download_api_ine_report())

    def test_contact_fiscal_document_is_its_vat(self):
        self._skip_if_localized()
        partner = self.env["res.partner"].create({"name": "No VAT"})
        self.assertEqual(
            partner._get_api_fiscal_document_values(),
            {"vatNumber": None, "vatDocumentType": None},
        )
        partner.vat = "ESA12345674"
        self.assertEqual(
            partner._get_api_fiscal_document_values(),
            {"vatNumber": "ESA12345674", "vatDocumentType": "02"},
        )
        self.assertEqual(self.env["res.partner"]._get_api_vat_search_fields(), ["vat"])

    def test_contact_found_by_vat(self):
        partner = self.env["res.partner"].create(
            {"name": "VAT Company", "is_company": True, "vat": "ESA12345674"}
        )
        found = self._service("partners").get_partner_by_vat_number("A12345674")
        self.assertEqual(found.id, partner.id)
        self.assertEqual(found.vatNumber, "ESA12345674")
        self.assertEqual(found.vatDocumentType, "02")

    def test_document_other_than_vat_is_not_stored(self):
        self._skip_if_localized()
        service = self._service("partners")
        info = self.env.datamodels["pms.partner.info"](
            vatNumber="P1111111", vatDocumentType="03"
        )
        self.assertEqual(service._get_partner_fiscal_document_vals(info), {})
        info = self.env.datamodels["pms.partner.info"](
            vatNumber="ESA12345674", vatDocumentType="02"
        )
        self.assertEqual(
            service._get_partner_fiscal_document_vals(info), {"vat": "ESA12345674"}
        )

    def test_identity_document_hooks_are_neutral(self):
        self._skip_if_localized()
        self.assertFalse(
            self.env["res.partner.id_number"].browse()._get_api_support_number()
        )
        checkin_partner = self.env["pms.checkin.partner"].new({})
        self.assertFalse(checkin_partner._get_api_support_number())
        self.assertEqual(
            checkin_partner._get_api_minors_values(),
            {
                "relationship": "",
                "responsibleCheckinPartnerId": None,
                "unaccompaniedMinors": False,
                "allGuestsMinors": False,
                "minorsAuthorizationFilename": None,
            },
        )
