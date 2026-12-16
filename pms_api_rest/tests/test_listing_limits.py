# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import datetime

from odoo.exceptions import ValidationError
from odoo.tests import tagged

from odoo.addons.base_rest.controllers.main import _PseudoCollection
from odoo.addons.component.core import WorkContext
from odoo.addons.pms.tests.common import TestPms

from ..models.pms_api_listing_limits import (
    PARAM_MAX_DAYS,
    PARAM_MAX_PAGE_SIZE,
    PARAM_MAX_UNPAGED,
    PARAM_MAX_UNPAGED_RESERVATIONS,
)


@tagged("post_install", "-at_install")
class TestListingLimits(TestPms):
    """A single request to a listing endpoint cannot return a whole hotel: page
    size, date range and unpaged size are bounded, with an explicit error."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(user=cls.env["res.users"].browse(1))
        cls.env.user.pms_property_ids = [(4, cls.pms_property1.id)]
        room_type = cls.env["pms.room.type"].create(
            {
                "pms_property_ids": [cls.pms_property1.id],
                "name": "Listing limits",
                "default_code": "LLM",
                "class_id": cls.room_type_class1.id,
                "list_price": 50,
            }
        )
        rooms = cls.env["pms.room"]
        for name in ("Room L1", "Room L2", "Room L3"):
            rooms |= cls.env["pms.room"].create(
                {
                    "pms_property_id": cls.pms_property1.id,
                    "name": name,
                    "room_type_id": room_type.id,
                    "capacity": 2,
                }
            )
        partner = cls.env["res.partner"].create({"name": "Listing booker"})
        channel = cls.env["pms.sale.channel"].create(
            {"name": "Listing door", "channel_type": "direct"}
        )
        cls.checkin = datetime.date.today() + datetime.timedelta(days=10)
        cls.reservations = cls.env["pms.reservation"]
        for room in rooms:
            cls.reservations |= cls.env["pms.reservation"].create(
                {
                    "pms_property_id": cls.pms_property1.id,
                    "checkin": cls.checkin,
                    "checkout": cls.checkin + datetime.timedelta(days=2),
                    "adults": 1,
                    "room_type_id": room_type.id,
                    "preferred_room_id": room.id,
                    "partner_id": partner.id,
                    "sale_channel_origin_id": channel.id,
                }
            )
        cls.folio_ids = cls.reservations.mapped("folio_id").ids

    def _service(self, usage):
        collection = _PseudoCollection("pms.services", self.env)
        work = WorkContext(
            model_name="rest.service.registration", collection=collection
        )
        return work.component(usage=usage)

    def _set(self, key, value):
        self.env["ir.config_parameter"].sudo().set_param(key, str(value))

    def _folio_param(self, **values):
        return self.env.datamodels["pms.folio.search.param"](
            pmsPropertyId=self.pms_property1.id, **values
        )

    def _range(self, days):
        date_from = self.checkin - datetime.timedelta(days=1)
        return {
            "dateFrom": str(date_from),
            "dateTo": str(date_from + datetime.timedelta(days=days)),
        }

    def test_a_folio_date_range_over_the_maximum_is_refused(self):
        self._set(PARAM_MAX_DAYS, 93)
        with self.assertRaises(ValidationError):
            self._service("folios").get_folios(self._folio_param(**self._range(94)))

    def test_a_folio_date_range_within_the_maximum_is_served(self):
        self._set(PARAM_MAX_DAYS, 93)
        folios = self._service("folios").get_folios(
            self._folio_param(**self._range(93))
        )
        self.assertEqual(
            {f.id for f in folios} & set(self.folio_ids), set(self.folio_ids)
        )

    def test_a_page_over_the_maximum_is_refused(self):
        self._set(PARAM_MAX_PAGE_SIZE, 1000)
        with self.assertRaises(ValidationError):
            self._service("folios").get_folios(self._folio_param(limit=1001))

    def test_too_many_folios_without_pages_is_refused_and_pages_are_served(self):
        self._set(PARAM_MAX_UNPAGED, 2)
        with self.assertRaises(ValidationError):
            self._service("folios").get_folios(self._folio_param(ids=self.folio_ids))
        page = self._service("folios").get_folios(
            self._folio_param(ids=self.folio_ids, limit=2)
        )
        self.assertEqual(len(page), 2)

    def test_a_limit_set_to_zero_is_switched_off(self):
        self._set(PARAM_MAX_DAYS, 0)
        self._set(PARAM_MAX_UNPAGED, 0)
        folios = self._service("folios").get_folios(
            self._folio_param(**self._range(400))
        )
        self.assertTrue(set(self.folio_ids) <= {f.id for f in folios})

    def test_too_many_partners_without_pages_is_refused(self):
        self._set(PARAM_MAX_UNPAGED, 1)
        param = self.env.datamodels["pms.partner.search.param"]()
        with self.assertRaises(ValidationError):
            self._service("partners").get_partners(param)
        paged = self.env.datamodels["pms.partner.search.param"](limit=1)
        self.assertEqual(len(self._service("partners").get_partners(paged).partners), 1)

    def test_reservations_can_be_read_in_pages(self):
        ids = self.reservations.ids
        service = self._service("reservations")
        pages = [
            service.get_reservations(
                self.env.datamodels["pms.reservation.search.param"](
                    pmsPropertyId=self.pms_property1.id, ids=ids, limit=2, offset=offset
                )
            )
            for offset in (0, 2)
        ]
        read = [r.id for page in pages for r in page]
        self.assertEqual(sorted(read), sorted(ids))
        self.assertEqual([len(page) for page in pages], [2, 1])

    def test_reservations_without_pages_are_served_unless_switched_on(self):
        ids = self.reservations.ids
        param = self.env.datamodels["pms.reservation.search.param"](
            pmsPropertyId=self.pms_property1.id, ids=ids
        )
        self.assertEqual(
            len(self._service("reservations").get_reservations(param)), len(ids)
        )
        self._set(PARAM_MAX_UNPAGED_RESERVATIONS, 2)
        with self.assertRaises(ValidationError):
            self._service("reservations").get_reservations(param)
