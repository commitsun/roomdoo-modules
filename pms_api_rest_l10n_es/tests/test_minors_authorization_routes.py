# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""The routes of the guardian authorization of unaccompanied minors, called
over HTTP: the upload is read from the ``file`` part of a multipart request,
and the download is an opaque file."""

import base64
import datetime
import time

import jwt

from odoo.tests import HttpCase, tagged
from odoo.tools import mute_logger

from odoo.addons.pms.tests.common import TestPms


@tagged("post_install", "-at_install")
class TestMinorsAuthorizationRoutes(TestPms, HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.ref("base.user_admin").write(
            {
                "company_ids": [(4, cls.company1.id)],
                "pms_property_ids": [(4, cls.pms_property1.id)],
            }
        )
        room_type = cls.env["pms.room.type"].create(
            {
                "pms_property_ids": [cls.pms_property1.id],
                "name": "Double Routes",
                "default_code": "DBL_RTE",
                "class_id": cls.room_type_class1.id,
                "list_price": 30,
            }
        )
        cls.env["pms.room"].create(
            {
                "pms_property_id": cls.pms_property1.id,
                "name": "Room 201",
                "room_type_id": room_type.id,
                "capacity": 2,
            }
        )
        cls.reservation = cls.env["pms.reservation"].create(
            {
                "pms_property_id": cls.pms_property1.id,
                "checkin": datetime.date.today(),
                "checkout": datetime.date.today() + datetime.timedelta(days=2),
                "adults": 1,
                "room_type_id": room_type.id,
                "partner_id": cls.env["res.partner"].create({"name": "Booker"}).id,
                "sale_channel_origin_id": cls.env["pms.sale.channel"]
                .create({"name": "Direct routes", "channel_type": "direct"})
                .id,
            }
        )
        cls.checkin_partner = cls.reservation.checkin_partner_ids[0]
        cls.folio = cls.reservation.folio_id

    def setUp(self):
        super().setUp()
        # A request without a session only reaches a database when the server
        # has a single one.
        self.authenticate(None, None)

    def _headers(self):
        validator = (
            self.env["auth.jwt.validator"].sudo()._get_validator_by_name("api_pms")
        )
        token = jwt.encode(
            {
                "aud": "api_pms",
                "iss": "pms",
                "exp": int(time.time()) + 600,
                "username": "admin",
            },
            key=validator.secret_key,
            algorithm=validator.secret_algorithm,
        )
        return {"Authorization": f"Bearer {token}"}

    def _url(self, upload=False):
        prefix = "/api/reservations/p/" if upload else "/api/reservations/"
        return (
            f"{prefix}{self.reservation.id}/checkin-partners/"
            f"{self.checkin_partner.id}/minors-authorization"
        )

    def test_upload_stores_the_file_part(self):
        response = self.url_open(
            self._url(upload=True),
            files={"file": ("authorization.pdf", b"scanned pdf")},
            headers=self._headers(),
            method="PUT",
        )
        self.env.invalidate_all()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), self.checkin_partner.id)
        self.assertEqual(
            base64.b64decode(self.folio.ses_minors_authorization), b"scanned pdf"
        )
        self.assertEqual(
            self.folio.ses_minors_authorization_filename, "authorization.pdf"
        )

    @mute_logger("odoo.http")
    def test_upload_without_a_file_part_is_a_bad_request(self):
        # A part named file that is not a file does not count either.
        response = self.url_open(
            self._url(upload=True),
            files={"file": (None, "not a file")},
            headers=self._headers(),
            method="PUT",
        )
        self.env.invalidate_all()

        self.assertEqual(response.status_code, 400)
        self.assertIn("file", response.json()["description"])
        self.assertFalse(self.folio.ses_minors_authorization)

    def test_download_is_an_opaque_file(self):
        self.folio.write(
            {
                "ses_minors_authorization": base64.b64encode(b"<svg/>"),
                "ses_minors_authorization_filename": "authorization.svg",
            }
        )

        response = self.url_open(self._url(), headers=self._headers())

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"<svg/>")
        self.assertEqual(response.headers["Content-Type"], "application/octet-stream")
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("attachment", response.headers["Content-Disposition"])
        self.assertIn("authorization.svg", response.headers["Content-Disposition"])

    def test_delete_removes_the_file(self):
        self.folio.write(
            {
                "ses_minors_authorization": base64.b64encode(b"scanned pdf"),
                "ses_minors_authorization_filename": "authorization.pdf",
            }
        )

        response = self.url_open(self._url(), headers=self._headers(), method="DELETE")
        self.env.invalidate_all()

        self.assertEqual(response.status_code, 200)
        self.assertFalse(self.folio.ses_minors_authorization)
        self.assertFalse(self.folio.ses_minors_authorization_filename)
