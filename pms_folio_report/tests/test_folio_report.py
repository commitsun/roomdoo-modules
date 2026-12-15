import datetime
import io
import json
from urllib.parse import urlencode

import openpyxl

from odoo.tests import HttpCase, tagged

from odoo.addons.pms.tests.common import TestPms


@tagged("post_install", "-at_install")
class TestFolioReport(TestPms, HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        pms_property = cls.env["pms.property"].create(
            {
                "name": "Report Property",
                "company_id": cls.env.ref("base.main_company").id,
                "default_pricelist_id": cls.pricelist1.id,
            }
        )
        room_type = cls.env["pms.room.type"].create(
            {
                "pms_property_ids": [pms_property.id],
                "name": "Double Report",
                "default_code": "DBLR",
                "class_id": cls.room_type_class1.id,
                "list_price": 100,
            }
        )
        cls.env["pms.room"].create(
            {
                "pms_property_id": pms_property.id,
                "name": "Report 101",
                "room_type_id": room_type.id,
                "capacity": 2,
            }
        )
        guest = cls.env["res.partner"].create(
            {"name": "Report Guest", "mobile": "+34600000000"}
        )
        sale_channel = cls.env["pms.sale.channel"].create(
            {"name": "Report Door", "channel_type": "direct"}
        )
        today = datetime.date.today()
        reservation = cls.env["pms.reservation"].create(
            {
                "pms_property_id": pms_property.id,
                "checkin": today,
                "checkout": today + datetime.timedelta(days=2),
                "adults": 2,
                "room_type_id": room_type.id,
                "partner_id": guest.id,
                "sale_channel_origin_id": sale_channel.id,
            }
        )
        cls.folio = reservation.folio_id
        cls.folio.internal_comment = "Late arrival"
        admin = cls.env.ref("base.user_admin")
        admin.group_ids = [(4, cls.env.ref("pms.group_pms_user").id)]
        admin.pms_property_ids = [(4, pms_property.id)]

    def _download(self, report_type, report_name):
        url = f"/report/{report_type}/{report_name}/{self.folio.id}"
        query = urlencode({"data": json.dumps([url, report_type]), "context": "{}"})
        return self.url_open(f"/report/download?{query}")

    def test_excel_report(self):
        content, extension = self.env["ir.actions.report"]._render(
            "pms_folio_report.folio_report_xlsx", self.folio.ids
        )
        self.assertEqual(extension, "xlsx")
        workbook = openpyxl.load_workbook(io.BytesIO(content))
        self.assertEqual(
            workbook.sheetnames, ["Summary", "Reservations", "Room Detail"]
        )
        values = {
            sheet.title: {
                cell for row in sheet.iter_rows(values_only=True) for cell in row
            }
            for sheet in workbook.worksheets
        }
        for sheet in ("Summary", "Reservations"):
            for value in (
                self.folio.name,
                "Report Guest",
                "+34600000000",
                "Report Door",
            ):
                self.assertIn(value, values[sheet])
        self.assertIn("Comments: Late arrival", values["Summary"])
        self.assertIn("Late arrival", values["Reservations"])
        self.assertIn("Report 101", values["Reservations"])
        for value in ("Report 101", "Double Report", "Report Guest", "Late arrival"):
            self.assertIn(value, values["Room Detail"])

    def test_pdf_summary(self):
        content, extension = self.env["ir.actions.report"]._render(
            "pms_folio_report.folio_summary_pdf", self.folio.ids
        )
        self.assertEqual(extension, "pdf")
        self.assertTrue(content.startswith(b"%PDF-"))

    def test_download_pdf_summary(self):
        self.authenticate("admin", "admin")
        response = self._download("xlsx_pdf", "pms_folio_report.folio_summary_pdf")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Content-Type"], "application/pdf")
        self.assertIn(
            "Booking%20Summary%20%28PDF%29.pdf",
            response.headers["Content-Disposition"],
        )
        self.assertTrue(response.content.startswith(b"%PDF-"))

    def test_download_excel_report(self):
        """Any other report type goes on to report_xlsx and the core."""
        self.authenticate("admin", "admin")
        response = self._download("xlsx", "pms_folio_report.folio_report_xlsx")
        self.assertEqual(response.status_code, 200)
        self.assertIn(
            "Booking%20Report%20%28Excel%29.xlsx",
            response.headers["Content-Disposition"],
        )
        workbook = openpyxl.load_workbook(io.BytesIO(response.content))
        self.assertEqual(len(workbook.sheetnames), 3)
