# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import datetime

from odoo.tests import tagged

from odoo.addons.base_rest.controllers.main import _PseudoCollection
from odoo.addons.component.core import WorkContext
from odoo.addons.pms.tests.common import TestPms


@tagged("post_install", "-at_install")
class TestReservationsToAssign(TestPms):
    """The to-assign list of GET /reservations returns the reservations the
    to-assign counter counts: upcoming, not cancelled and not out of service."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(user=cls.env["res.users"].browse(1))
        cls.env.user.write(
            {
                "pms_property_ids": [(4, cls.pms_property1.id)],
                "pms_property_id": cls.pms_property1.id,
            }
        )
        cls.room_type = cls.env["pms.room.type"].create(
            {
                "pms_property_ids": [cls.pms_property1.id],
                "name": "To assign",
                "default_code": "TA",
                "class_id": cls.room_type_class1.id,
                "list_price": 50,
            }
        )
        cls.partner = cls.env["res.partner"].create({"name": "To assign booker"})
        cls.channel = cls.env["pms.sale.channel"].create(
            {"name": "To assign door", "channel_type": "direct"}
        )
        cls.closure_reason = cls.env["room.closure.reason"].create(
            {"name": "To assign works", "description": "Works in the room"}
        )
        for number in range(1, 4):
            cls.env["pms.room"].create(
                {
                    "pms_property_id": cls.pms_property1.id,
                    "name": f"To assign room {number}",
                    "room_type_id": cls.room_type.id,
                    "capacity": 2,
                }
            )
        # Without a room chosen by a person the room is assigned
        # automatically and the reservation waits to be assigned, as the
        # reservations that come from the channels.
        today = datetime.date.today()
        cls.upcoming = cls._reservation(today + datetime.timedelta(days=10))
        cls.cancelled = cls._reservation(today + datetime.timedelta(days=10))
        cls.cancelled.action_cancel()
        cls.out_of_service = cls._reservation(
            today + datetime.timedelta(days=10),
            reservation_type="out",
            closure_reason_id=cls.closure_reason.id,
        )
        cls.past = cls._reservation(today - datetime.timedelta(days=5))

    @classmethod
    def _reservation(cls, checkin, **values):
        return cls.env["pms.reservation"].create(
            {
                "pms_property_id": cls.pms_property1.id,
                "checkin": checkin,
                "checkout": checkin + datetime.timedelta(days=2),
                "adults": 1,
                "room_type_id": cls.room_type.id,
                "partner_id": cls.partner.id,
                "sale_channel_origin_id": cls.channel.id,
                **values,
            }
        )

    def _to_assign_list(self):
        collection = _PseudoCollection("pms.services", self.env)
        work = WorkContext(
            model_name="rest.service.registration", collection=collection
        )
        service = work.component(usage="reservations")
        found = service.get_reservations(
            self.env.datamodels["pms.reservation.search.param"](
                pmsPropertyId=self.pms_property1.id, toAssign=True
            )
        )
        return {reservation.id for reservation in found}

    def test_the_reservations_are_waiting_for_a_room(self):
        reservations = self.upcoming | self.cancelled | self.out_of_service | self.past
        self.assertTrue(all(reservations.mapped("to_assign")))
        self.assertEqual(self.cancelled.state, "cancel")
        self.assertEqual(self.out_of_service.reservation_type, "out")

    def test_an_upcoming_reservation_is_listed(self):
        self.assertIn(self.upcoming.id, self._to_assign_list())

    def test_a_cancelled_reservation_is_not_listed(self):
        self.assertNotIn(self.cancelled.id, self._to_assign_list())

    def test_an_out_of_service_block_is_not_listed(self):
        self.assertNotIn(self.out_of_service.id, self._to_assign_list())

    def test_a_past_reservation_is_not_listed(self):
        self.assertNotIn(self.past.id, self._to_assign_list())

    def test_the_list_and_the_counter_agree(self):
        collection = _PseudoCollection("pms.services", self.env)
        work = WorkContext(
            model_name="rest.service.registration", collection=collection
        )
        counter = work.component(usage="notifications")
        count = counter.get_reservations_to_assign_notifications(
            self.env.datamodels["pms.notification.search"](
                pmsPropertyId=self.pms_property1.id
            )
        )
        self.assertEqual(count.numReservationsToAssign, len(self._to_assign_list()))
