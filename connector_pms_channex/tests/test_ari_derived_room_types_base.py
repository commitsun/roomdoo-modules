# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""What moves the price of a base room type with no item of its own, and with
it the prices of the room types priced from it: the list price of its
product, and the category of its product where a pricelist has a rule for it.
An archived base moves them all the same: pms prices them from it, archived or
not."""

from odoo.tests import tagged

from .test_ari_derived_room_types_pricelists import ChannexDerivedRoomTypesCase


@tagged("post_install", "-at_install")
class TestChannexDerivedRoomTypesFollowTheBase(ChannexDerivedRoomTypesCase):
    def setUp(self):
        super().setUp()
        self._sell()

    def _list_price_of_the_double(self, price):
        self.room_type.product_id.product_tmpl_id.list_price = price
        self._publish()

    def _double_without_item(self):
        """The Double priced by the list price of its product, at 100."""
        self._list_price_of_the_double(100)
        self.room_item.unlink()
        self._publish()
        self.assertEqual(
            self._price(self.room_type, self.pricelist, self.night), "100.00"
        )
        self.assertEqual(self._price(self.studio, self.pricelist, self.night), "78.00")

    def _assert_double_at_150(self, nights):
        for night in nights:
            # 150 - 22 % = 117; 117 - 15 % = 99.45.
            self.assertEqual(self._price(self.studio, self.pricelist, night), "117.00")
            self.assertEqual(self._price(self.single, self.pricelist, night), "99.00")

    def test_a_new_list_price_of_the_base_reaches_the_derived_room_types(self):
        self._double_without_item()

        self._list_price_of_the_double(150)

        nights = (self.first, self.night, self.last)
        for night in nights:
            self.assertEqual(
                self._price(self.room_type, self.pricelist, night), "150.00"
            )
        self._assert_double_at_150(nights)

    def test_a_new_price_of_an_archived_base_reaches_the_derived_room_types(self):
        self.room_type.active = False
        self._publish()

        self._new_price_of_the_double(150)

        self._assert_double_at_150([self.night])
        self.assertEqual(
            self._price(self.studio, self.pricelist, self._days(1)), "78.00"
        )

    def test_a_new_list_price_of_an_archived_base_reaches_the_derived_room_types(
        self,
    ):
        self._double_without_item()
        self.room_type.active = False
        self._publish()

        self._list_price_of_the_double(150)

        self._assert_double_at_150((self.first, self.night, self.last))

    def test_moving_the_base_to_a_category_with_a_rule_reprices_them(self):
        """A pricelist with a rule for every product, + 12 %, and one at the
        price of the first pricelist for a category."""
        category = self.env["product.category"].create({"name": "Category CHX"})
        category_pricelist = self._pricelist(
            "Category PL",
            {
                **self._percentage(0),
                "applied_on": "2_product_category",
                "categ_id": category.id,
            },
            self._percentage(12),
        )
        self._sell(category_pricelist)
        # 100 + 12 % = 112; 112 - 22 % = 87.36.
        self.assertEqual(
            self._price(self.room_type, category_pricelist, self.night), "112.00"
        )
        self.assertEqual(
            self._price(self.studio, category_pricelist, self.night), "87.00"
        )

        self.room_type.product_id.product_tmpl_id.categ_id = category
        self._publish()

        # The rule of the category: 100; 100 - 22 % = 78.
        for night in (self.first, self.night, self.last):
            self.assertEqual(
                self._price(self.room_type, category_pricelist, night), "100.00"
            )
            self.assertEqual(
                self._price(self.studio, category_pricelist, night), "78.00"
            )
