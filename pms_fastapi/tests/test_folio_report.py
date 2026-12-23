import os
from unittest.mock import patch

from fastapi import status

from odoo.tests import tagged

from odoo.addons.pms_fastapi.tests.common import CommonTestCheckin

PDF_RENDERER = "odoo.addons.pms_folio_report.report.pms_folio_report_pdf"
FAKE_PDF = b"%PDF-1.4 fake"
XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def fake_libreoffice(command, **kwargs):
    """Write the PDF that LibreOffice would convert, without running it."""
    outdir = command[command.index("--outdir") + 1]
    with open(os.path.join(outdir, "report.pdf"), "wb") as pdf:
        pdf.write(FAKE_PDF)
    return b""


@tagged("post_install", "-at_install")
class TestFolioReport(CommonTestCheckin):
    """POST /folios/report renders the reports of pms_folio_report, which
    check the folios with the Odoo access rights of the user asking for them.
    The API has access rules of its own, and its users need not have those
    rights: the reports are rendered for every user the API lets in."""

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

    def _post_report(self, report_format, folios):
        ids = "".join(f"&ids={folio_id}" for folio_id in folios.ids)
        with self._create_test_client(raise_server_exceptions=False) as test_client:
            self._login(test_client)
            return test_client.post(f"/folios/report?format={report_format}{ids}")

    def _assert_reports_of_own_folio(self):
        response = self._post_report("xlsx", self.folio)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertEqual(response.headers["content-type"], XLSX_MEDIA_TYPE)
        # An xlsx file is a zip archive
        self.assertTrue(response.content.startswith(b"PK"))
        response = self._post_report("pdf", self.folio)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertEqual(response.content, FAKE_PDF)

    def test_internal_user_without_pms_groups(self):
        # The API lets every internal user in, whatever their groups
        self.assertFalse(self.test_user.share)
        self.assertFalse(self.test_user.has_group("pms.group_pms_user"))
        self._assert_reports_of_own_folio()

    def test_portal_receptionist(self):
        self.test_user.write(
            {
                "groups_id": [(6, 0, self.env.ref("base.group_portal").ids)],
                "pms_api_user_role": "receptionist",
            }
        )
        self._assert_reports_of_own_folio()

    def test_folio_of_another_property_is_refused(self):
        other_user = self._create_other_property_user(same_company=True)
        other_folio = self.env["pms.folio"].create(
            {
                "pms_property_id": other_user.pms_property_ids.id,
                "partner_name": "Other property customer",
            }
        )
        for report_format in ("xlsx", "pdf"):
            with self.subTest(report_format=report_format):
                response = self._post_report(report_format, other_folio)
                self.assertEqual(
                    response.status_code, status.HTTP_403_FORBIDDEN, response.text
                )
        self.libreoffice.assert_not_called()
