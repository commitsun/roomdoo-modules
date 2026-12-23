# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import datetime

from odoo.exceptions import ValidationError
from odoo.tests import tagged

from odoo.addons.base_rest.controllers.main import _PseudoCollection
from odoo.addons.component.core import WorkContext
from odoo.addons.pms.tests.common import TestPms

from ..models.pms_api_listing_limits import (
    PARAM_LIMITS_EXEMPT_ADDRESSES,
    PARAM_MAX_UNPAGED_RESERVATIONS,
)

INTEGRATION = "203.0.113.7"
ELSEWHERE = "198.51.100.9"


@tagged("post_install", "-at_install")
class TestListingToAssignBound(TestPms):
    """The reservations to assign, asked without pages as the app does, are
    served up to the unpaged bound, the nearest arrivals first, instead of
    being refused. Any other listing over the bound is still refused."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(user=cls.env["res.users"].browse(1))
        cls.env.user.pms_property_ids = [(4, cls.pms_property1.id)]
        room_type = cls.env["pms.room.type"].create(
            {
                "pms_property_ids": [cls.pms_property1.id],
                "name": "To assign bound",
                "default_code": "TAB",
                "class_id": cls.room_type_class1.id,
                "list_price": 50,
            }
        )
        for number in range(1, 5):
            cls.env["pms.room"].create(
                {
                    "pms_property_id": cls.pms_property1.id,
                    "name": f"To assign bound room {number}",
                    "room_type_id": room_type.id,
                    "capacity": 2,
                }
            )
        partner = cls.env["res.partner"].create({"name": "To assign bound booker"})
        channel = cls.env["pms.sale.channel"].create(
            {"name": "To assign bound door", "channel_type": "direct"}
        )
        # Created out of arrival order, so that the nearest arrivals are not
        # the first records. Without a room chosen by a person the room is
        # assigned automatically and the reservation waits to be assigned.
        today = datetime.date.today()
        cls.arriving_in = {}
        for days in (9, 3, 7, 5):
            checkin = today + datetime.timedelta(days=days)
            cls.arriving_in[days] = cls.env["pms.reservation"].create(
                {
                    "pms_property_id": cls.pms_property1.id,
                    "checkin": checkin,
                    "checkout": checkin + datetime.timedelta(days=1),
                    "adults": 1,
                    "room_type_id": room_type.id,
                    "partner_id": partner.id,
                    "sale_channel_origin_id": channel.id,
                }
            )
        cls.reservations = cls.env["pms.reservation"].concat(*cls.arriving_in.values())

    def _set(self, key, value):
        self.env["ir.config_parameter"].sudo().set_param(key, str(value))

    def _call_from(self, address):
        limits = self.env["pms.api.listing.limits"]
        self.patch(type(limits), "_client_address", lambda self: address)

    def _listed(self, **values):
        collection = _PseudoCollection("pms.services", self.env)
        work = WorkContext(
            model_name="rest.service.registration", collection=collection
        )
        found = work.component(usage="reservations").get_reservations(
            self.env.datamodels["pms.reservation.search.param"](
                pmsPropertyId=self.pms_property1.id, **values
            )
        )
        return [reservation.id for reservation in found]

    def _arriving_in(self, *days):
        return [self.arriving_in[day].id for day in days]

    def test_the_reservations_are_waiting_for_a_room(self):
        self.assertTrue(all(self.reservations.mapped("to_assign")))
        self.assertNotIn("cancel", self.reservations.mapped("state"))
        self.assertEqual(set(self.reservations.mapped("reservation_type")), {"normal"})

    def test_without_pages_the_nearest_arrivals_are_served_up_to_the_bound(self):
        self._set(PARAM_MAX_UNPAGED_RESERVATIONS, 2)
        self.assertEqual(self._listed(toAssign=True), self._arriving_in(3, 5))
        self._set(PARAM_MAX_UNPAGED_RESERVATIONS, 10)
        self.assertEqual(self._listed(toAssign=True), self._arriving_in(3, 5, 7, 9))

    def test_an_explicit_page_is_served_as_asked_and_not_cut_to_the_bound(self):
        self._set(PARAM_MAX_UNPAGED_RESERVATIONS, 2)
        by_id = sorted(self.reservations.ids)
        self.assertEqual(self._listed(toAssign=True, limit=3), by_id[:3])
        self.assertEqual(self._listed(toAssign=True, limit=3, offset=3), by_id[3:])

    def test_other_listings_without_pages_over_the_bound_are_refused(self):
        self._set(PARAM_MAX_UNPAGED_RESERVATIONS, 2)
        with self.assertRaises(ValidationError):
            self._listed()
        with self.assertRaises(ValidationError):
            self._listed(toAssign=False, ids=self.reservations.ids)

    def test_an_exempt_address_gets_the_whole_list(self):
        self._set(PARAM_MAX_UNPAGED_RESERVATIONS, 2)
        self._set(PARAM_LIMITS_EXEMPT_ADDRESSES, INTEGRATION)
        self._call_from(INTEGRATION)
        self.assertEqual(
            sorted(self._listed(toAssign=True)), sorted(self.reservations.ids)
        )

    def test_a_bound_switched_off_serves_the_whole_list(self):
        self._set(PARAM_MAX_UNPAGED_RESERVATIONS, 0)
        self.assertEqual(
            sorted(self._listed(toAssign=True)), sorted(self.reservations.ids)
        )

    def test_an_address_that_is_not_exempt_gets_the_nearest_arrivals(self):
        self._set(PARAM_MAX_UNPAGED_RESERVATIONS, 2)
        self._set(PARAM_LIMITS_EXEMPT_ADDRESSES, INTEGRATION)
        self._call_from(ELSEWHERE)
        self.assertEqual(self._listed(toAssign=True), self._arriving_in(3, 5))

    def test_a_bound_below_zero_refuses_as_for_any_other_listing(self):
        # Never handed to the search as a size, which the database would reject
        # with an error of its own.
        self._set(PARAM_MAX_UNPAGED_RESERVATIONS, -5)
        with self.assertRaises(ValidationError):
            self._listed(toAssign=True)
