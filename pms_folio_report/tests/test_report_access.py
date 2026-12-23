import os
from unittest.mock import patch

from odoo.exceptions import AccessError
from odoo.tests import tagged

from odoo.addons.pms.tests.common import TestPms

XLSX_REPORT = "pms_folio_report.folio_report_xlsx"
PDF_REPORT = "pms_folio_report.folio_summary_pdf"
PDF_RENDERER = "odoo.addons.pms_folio_report.report.pms_folio_report_pdf"
FAKE_PDF = b"%PDF-1.4 fake"


def fake_libreoffice(command, **kwargs):
    """Write the PDF that LibreOffice would convert, without running it."""
    outdir = command[command.index("--outdir") + 1]
    with open(os.path.join(outdir, "report.pdf"), "wb") as pdf:
        pdf.write(FAKE_PDF)
    return b""


@tagged("post_install", "-at_install")
class TestFolioReportAccess(TestPms):
    """Both reports read the folios with sudo, and the ids come from the
    request: they must refuse the folios that the user cannot read."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.pms_property2 = cls.env["pms.property"].create(
            {
                "name": "Property 2",
                "company_id": cls.company1.id,
                "default_pricelist_id": cls.pricelist1.id,
            }
        )
        cls.own_folio = cls._create_folio(cls.pms_property1)
        cls.other_folio = cls._create_folio(cls.pms_property2)
        cls.internal_groups = cls.env.ref("base.group_user") | cls.env.ref(
            "pms.group_pms_user"
        )
        # Works at the first property only
        cls.hotel_user = cls._create_user(
            "hotel_user", cls.internal_groups, properties=cls.pms_property1
        )
        cls.portal_user = cls._create_user(
            "portal_user", cls.env.ref("base.group_portal")
        )

    def setUp(self):
        super().setUp()
        # The PDF is not converted: the tests only need to know whether the
        # conversion is reached.
        self.startPatcher(
            patch(f"{PDF_RENDERER}.find_in_path", return_value="libreoffice")
        )
        self.libreoffice = self.startPatcher(
            patch(
                f"{PDF_RENDERER}.subprocess.check_output",
                side_effect=fake_libreoffice,
            )
        )

    @classmethod
    def _create_folio(cls, pms_property):
        return cls.env["pms.folio"].create(
            {
                "pms_property_id": pms_property.id,
                "partner_name": f"Guest of {pms_property.name}",
            }
        )

    @classmethod
    def _create_user(cls, login, groups, companies=None, properties=None):
        companies = companies or cls.company1
        properties = properties or cls.env["pms.property"]
        return (
            cls.env["res.users"]
            .with_context(no_reset_password=True)
            .create(
                {
                    "name": login,
                    "login": login,
                    "company_id": companies[0].id,
                    "company_ids": [(6, 0, companies.ids)],
                    "pms_property_ids": [(6, 0, properties.ids)],
                    "pms_property_id": properties[:1].id,
                    "groups_id": [(6, 0, groups.ids)],
                }
            )
        )

    def _get_report(self, user, report_name):
        # As the report controller does: the report is fetched with sudo
        return (
            self.env["ir.actions.report"]
            .with_user(user)
            ._get_report_from_name(report_name)
        )

    def _render_xlsx(self, user, folios, **context):
        report = self._get_report(user, XLSX_REPORT).with_context(**context)
        return report._render_xlsx(XLSX_REPORT, folios.ids, data=None)

    def _render_pdf(self, user, records, report_ref=PDF_REPORT):
        report = self._get_report(user, PDF_REPORT)
        return report._render_xlsx_pdf(report_ref, records.ids, data=None)

    # ------------------------------------------------------------------
    # Excel
    # ------------------------------------------------------------------

    def test_xlsx_hotel_user_prints_own_folio(self):
        content, report_format = self._render_xlsx(self.hotel_user, self.own_folio)
        self.assertEqual(report_format, "xlsx")
        self.assertTrue(content)

    def test_xlsx_folio_of_another_property_is_refused(self):
        for folios in (self.other_folio, self.own_folio | self.other_folio):
            with self.subTest(folios=folios.ids), self.assertRaises(AccessError):
                self._render_xlsx(self.hotel_user, folios)

    def test_xlsx_portal_user_is_refused(self):
        with self.assertRaises(AccessError):
            self._render_xlsx(self.portal_user, self.own_folio)

    def test_xlsx_portal_user_of_the_property_prints_its_folio(self):
        # The PMS API users can be portal users that work at a property
        user = self._create_user(
            "api_user",
            self.env.ref("base.group_portal"),
            properties=self.pms_property1,
        )
        content, report_format = self._render_xlsx(user, self.own_folio)
        self.assertEqual(report_format, "xlsx")
        self.assertTrue(content)
        with self.assertRaises(AccessError):
            self._render_xlsx(user, self.other_folio)

    def test_xlsx_superuser_prints_any_folio(self):
        # The folio API renders the reports as the superuser, after its own
        # access checks
        folios = self.own_folio | self.other_folio
        content, report_format = self.env["ir.actions.report"]._render(
            XLSX_REPORT, folios.ids
        )
        self.assertEqual(report_format, "xlsx")
        self.assertTrue(content)

    def test_xlsx_spoofed_active_model_is_refused(self):
        # The records are browsed in the model of the context: other records
        # that the user can read are not printed as if they were folios.
        report_model = (
            self.env["report.pms_folio_report.folio_report_xlsx"]
            .with_user(self.hotel_user)
            .with_context(active_model="res.partner")
        )
        with self.assertRaises(AccessError):
            report_model.create_xlsx_report(self.hotel_user.partner_id.ids, None)

    def test_xlsx_every_company_of_the_user_counts(self):
        # The company selected in the request may not be the company of the
        # folios of a user working at several companies.
        company2 = self.env["res.company"].create({"name": "Company 2"})
        pms_property3 = self.env["pms.property"].create(
            {
                "name": "Property 3",
                "company_id": company2.id,
                "default_pricelist_id": self.pricelist1.id,
            }
        )
        folio = self._create_folio(pms_property3)
        user = self._create_user(
            "chain_user",
            self.internal_groups,
            companies=self.company1 | company2,
            properties=self.pms_property1 | pms_property3,
        )
        content, report_format = self._render_xlsx(
            user, folio, allowed_company_ids=self.company1.ids
        )
        self.assertEqual(report_format, "xlsx")
        self.assertTrue(content)

    # ------------------------------------------------------------------
    # PDF
    # ------------------------------------------------------------------

    def test_pdf_hotel_user_prints_own_folio(self):
        self.assertEqual(
            self._render_pdf(self.hotel_user, self.own_folio), (FAKE_PDF, "pdf")
        )
        self.libreoffice.assert_called_once()

    def test_pdf_folio_of_another_property_is_refused(self):
        for folios in (self.other_folio, self.own_folio | self.other_folio):
            with self.subTest(folios=folios.ids), self.assertRaises(AccessError):
                self._render_pdf(self.hotel_user, folios)
        self.libreoffice.assert_not_called()

    def test_pdf_portal_user_is_refused(self):
        with self.assertRaises(AccessError):
            self._render_pdf(self.portal_user, self.own_folio)
        self.libreoffice.assert_not_called()

    def test_pdf_superuser_prints_any_folio(self):
        # The folio API renders the reports as the superuser, after its own
        # access checks
        folios = self.own_folio | self.other_folio
        self.assertEqual(
            self.env["ir.actions.report"]._render(PDF_REPORT, folios.ids),
            (FAKE_PDF, "pdf"),
        )

    def test_pdf_report_of_another_model_is_refused(self):
        # The report name comes from the URL: the records of another report
        # that the user can read are not printed as if they were folios.
        modules = self.env.ref("base.module_base")
        with self.assertRaises(AccessError):
            self._render_pdf(
                self.hotel_user, modules, report_ref="base.report_irmodulereference"
            )
        self.libreoffice.assert_not_called()
