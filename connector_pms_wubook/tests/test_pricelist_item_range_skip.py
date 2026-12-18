# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from datetime import date, timedelta

from odoo.exceptions import ValidationError
from odoo.tests.common import tagged

from odoo.addons.component.tests.common import TransactionComponentCase

from .test_master_sync import _make_backend_environment


@tagged("post_install", "-at_install")
class TestPricelistItemRangeSkip(TransactionComponentCase):
    """Fixed-price items over a date range on products that are not room
    types bound to the backend (board services, extras) must be skipped by
    the export mapper instead of blocking the whole pricelist. Room type
    items over a range keep raising, since Wubook only takes daily prices.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _make_backend_environment(cls)
        cls.env["channel.wubook.pms.room.type"].create(
            {
                "odoo_id": cls.room_type_a.id,
                "backend_id": cls.backend.id,
                "external_id": 9999,
            }
        )
        cls.board_product = cls.env["product.product"].create(
            {"name": "Breakfast RS", "type": "service", "list_price": 8.0}
        )
        cls.unbound_product = cls.env["product.product"].create(
            {"name": "RT-RS unbound product", "type": "service", "list_price": 90.0}
        )
        cls.unbound_room_type = cls.env["pms.room.type"].create(
            {
                "name": "RT-RS unbound",
                "default_code": "RTRSU",
                "class_id": cls.room_type_class.id,
                "product_id": cls.unbound_product.id,
                "pms_property_ids": [(6, 0, [cls.pms_property.id])],
            }
        )
        cls.day = date.today() + timedelta(days=5)
        cls.range_end = cls.day + timedelta(days=30)

    def _item(self, product, date_from, date_to, price):
        return (
            0,
            0,
            {
                "applied_on": "0_product_variant",
                "compute_price": "fixed",
                "product_id": product.id,
                "fixed_price": price,
                "date_start_consumption": date_from,
                "date_end_consumption": date_to,
            },
        )

    def _create_pricelist(self, items):
        return self.env["product.pricelist"].create(
            {
                "name": "Range skip PL",
                "company_id": self.company.id,
                "item_ids": items,
            }
        )

    def _map_items(self, pricelist):
        binding = self.env["channel.wubook.product.pricelist"].create(
            {
                "odoo_id": pricelist.id,
                "backend_id": self.backend.id,
                "external_id": 4321,
            }
        )
        with self.backend.work_on("channel.wubook.product.pricelist") as work:
            mapper = work.component(usage="export.mapper")
            return mapper.map_record(binding).values().get("items", [])

    def test_board_item_range_does_not_block_export(self):
        pricelist = self._create_pricelist(
            [
                self._item(self.product_a, self.day, self.day, 70.0),
                self._item(self.board_product, self.day, self.range_end, 8.0),
            ]
        )
        board_item = pricelist.item_ids.filtered(
            lambda i: i.product_id == self.board_product
        )
        # Same item type as a room type price: this is what used to raise
        self.assertEqual(board_item.wubook_item_type, "standard")
        items = self._map_items(pricelist)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["date"], self.day)
        self.assertEqual(items[0]["price"], 70.0)

    def test_unbound_room_type_item_range_is_skipped(self):
        pricelist = self._create_pricelist(
            [
                self._item(self.product_a, self.day, self.day, 70.0),
                self._item(self.unbound_product, self.day, self.range_end, 90.0),
            ]
        )
        items = self._map_items(pricelist)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["price"], 70.0)

    def test_bound_room_type_item_range_still_raises(self):
        pricelist = self._create_pricelist(
            [self._item(self.product_a, self.day, self.range_end, 70.0)]
        )
        with self.assertRaisesRegex(
            ValidationError, "Consumption dates must be the same"
        ):
            self._map_items(pricelist)
