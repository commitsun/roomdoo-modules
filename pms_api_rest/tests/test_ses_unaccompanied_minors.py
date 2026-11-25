# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""The unaccompanied minors declaration and the relationship of minors with
their responsible adult are data of the Spanish guest registration. Without
that localization the API keeps them in its contract but ignores them: a
request that sends them does not fail, and nothing is reported back.

The Spanish behaviour is tested in pms_api_rest_l10n_es.
"""

import datetime

from odoo.tests import tagged

from odoo.addons.base_rest.controllers.main import _PseudoCollection
from odoo.addons.component.core import WorkContext
from odoo.addons.pms.tests.common import TestPms


@tagged("post_install", "-at_install")
class TestUnaccompaniedMinorsWithoutLocalization(TestPms):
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
                "name": "Double Minors",
                "default_code": "DBL_MIN",
                "class_id": cls.room_type_class1.id,
                "list_price": 30,
            }
        )
        cls.env["pms.room"].create(
            {
                "pms_property_id": cls.pms_property1.id,
                "name": "Room 101",
                "room_type_id": cls.room_type.id,
                "capacity": 2,
            }
        )
        cls.sale_channel = cls.env["pms.sale.channel"].create(
            {"name": "Direct minors", "channel_type": "direct"}
        )

    def setUp(self):
        super().setUp()
        if "ses_unaccompanied_minors" in self.env["pms.folio"]._fields:
            self.skipTest("The Spanish guest registration is installed")

    def _service(self):
        collection = _PseudoCollection("pms.services", self.env)
        work = WorkContext(
            model_name="rest.service.registration", collection=collection
        )
        return work.component(usage="reservations")

    def test_minors_data_is_ignored_and_reported_empty(self):
        reservation = self.env["pms.reservation"].create(
            {
                "pms_property_id": self.pms_property1.id,
                "checkin": datetime.date.today(),
                "checkout": datetime.date.today() + datetime.timedelta(days=2),
                "adults": 2,
                "room_type_id": self.room_type.id,
                "partner_id": self.env["res.partner"].create({"name": "Booker"}).id,
                "sale_channel_origin_id": self.sale_channel.id,
            }
        )
        minor, adult = reservation.checkin_partner_ids[:2]

        self._service().write_reservation_checkin_partner(
            reservation.id,
            minor.id,
            self.env.datamodels["pms.checkin.partner.info"](
                firstname="Lone",
                lastname="Minor",
                unaccompaniedMinors=True,
                relationship="PM",
                responsibleCheckinPartnerId=adult.id,
                documentSupportNumber="IGNORED",
            ),
        )

        self.assertEqual(minor.firstname, "Lone")
        guest = next(
            guest
            for guest in self._service().get_checkin_partners(reservation.id)
            if guest.id == minor.id
        )
        self.assertFalse(guest.unaccompaniedMinors)
        self.assertFalse(guest.allGuestsMinors)
        self.assertEqual(guest.relationship, "")
        self.assertIsNone(guest.responsibleCheckinPartnerId)
        self.assertIsNone(guest.documentSupportNumber)
        self.assertIsNone(guest.minorsAuthorizationFilename)
