# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""Room types priced from another one by a rounded percentage (Studio =
Double - 22 %, and Single = Studio - 15 %, both to whole amounts), sold
through pricelists priced from the first one: with a surcharge per room type,
with a percentage for every product, and through a pricelist that is not on
Channex itself.

Whatever moves the price of the Double, or the derivation of the Studio, has to
reach the rate plans of every one of them, in every pricelist priced from the
one that moved and on every night it moves: only the room type whose item
changed used to be published again."""

import unittest

from odoo.tests import tagged

from .test_ari_restrictions import ChannexRestrictionsCase

ROOM_TYPE_BINDING = "channel.channex.pms.room.type"


class ChannexDerivedRoomTypesCase(ChannexRestrictionsCase):
    """The Double at 100 in the pricelist, the Studio priced from it and the
    Single from the Studio, all of them on Channex."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if "price_base_room_type_id" not in cls.env["pms.room.type"]._fields:
            raise unittest.SkipTest("The pms module does not derive room type prices.")
        cls.studio = cls._make_derived_room_type(
            "Studio CHX", "STCX", cls.room_type, -22
        )
        cls.single = cls._make_derived_room_type("Single CHX", "SGCX", cls.studio, -15)

    @classmethod
    def _make_derived_room_type(cls, name, code, base, percent):
        room_type = cls._make_room_type(name, code)
        cls.env["pms.room"].create(
            {
                "name": f"{code}-1",
                "pms_property_id": cls.pms_property.id,
                "room_type_id": room_type.id,
                "capacity": 2,
            }
        )
        room_type.with_context(connector_no_export=True).write(
            {
                "price_base_room_type_id": base.id,
                "price_derivation_type": "percent",
                "price_derivation_value": percent,
                "price_derivation_rounding": 1,
            }
        )
        return room_type

    @classmethod
    def _pricelist(cls, name, *items):
        """A pricelist that sells the room only, with these items."""
        return cls.env["product.pricelist"].create(
            {
                "name": name,
                "company_id": cls.company.id,
                "board_service_ids": [(6, 0, [cls.room_only.id])],
                "item_ids": [(0, 0, item) for item in items],
            }
        )

    @classmethod
    def _surcharge(cls, room_type, amount, base_pricelist=None):
        """An item of the room type: its price in another pricelist, plus an
        amount."""
        return {
            "applied_on": "0_product_variant",
            "product_id": room_type.product_id.id,
            "compute_price": "formula",
            "base": "pricelist",
            "base_pricelist_id": (base_pricelist or cls.pricelist).id,
            "price_surcharge": amount,
            "pms_property_ids": [(6, 0, [cls.pms_property.id])],
        }

    @classmethod
    def _percentage(cls, percent, base_pricelist=None):
        """A rule for every product: its price in another pricelist, plus a
        percentage."""
        return {
            "applied_on": "3_global",
            "compute_price": "formula",
            "base": "pricelist",
            "base_pricelist_id": (base_pricelist or cls.pricelist).id,
            "price_discount": -percent,
        }

    def setUp(self):
        super().setUp()
        for room_type in (self.studio, self.single):
            self._bind_and_export(ROOM_TYPE_BINDING, room_type)
        # The pricelist is connected already: its rate plans for the derived
        # room types come from syncing them.
        self._settle(self.backend.channex_sync_rate_plans)

    def _sell(self, *pricelists):
        """Connect these pricelists, and publish everything."""
        for pricelist in pricelists:
            self._connect(pricelist)
        self._publish()
        self.server.calls.clear()

    def _price(self, room_type, pricelist, night):
        """What Channex holds for two adults, room only."""
        [rate_plan] = self._rate_plans().filtered(
            lambda plan: plan.room_type_binding_id.odoo_id == room_type
            and plan.pricelist_id == pricelist
            and plan.board_service_id == self.room_only
        )
        return self._rates(rate_plan, night)[2]

    def _new_price_of_the_double(self, price):
        """A price of its own for the Double, on one night."""
        self._item(
            self.room_type.product_id,
            price,
            date_start_consumption=self.night,
            date_end_consumption=self.night,
        )
        self._publish()


@tagged("post_install", "-at_install")
class TestChannexDerivedRoomTypesThroughPricelists(ChannexDerivedRoomTypesCase):
    """Sold through a pricelist priced from the first one with a surcharge
    per room type: OTA PL = the pricelist + 8 for the Double, + 4 for the
    Studio. The Single has no item there, so it is priced from the Studio
    there too."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ota_pricelist = cls._pricelist(
            "OTA PL",
            cls._surcharge(cls.room_type, 8),
            cls._surcharge(cls.studio, 4),
        )

    def setUp(self):
        super().setUp()
        self._sell(self.ota_pricelist)

    def test_every_room_type_is_published_through_both_pricelists(self):
        # 100 - 22 % = 78; + 4 in the OTA pricelist.
        self.assertEqual(self._price(self.studio, self.pricelist, self.night), "78.00")
        self.assertEqual(
            self._price(self.studio, self.ota_pricelist, self.night), "82.00"
        )
        self.assertEqual(
            self._price(self.room_type, self.ota_pricelist, self.night), "108.00"
        )
        # 78 - 15 % = 66.3, and 82 - 15 % = 69.7: whole amounts.
        self.assertEqual(self._price(self.single, self.pricelist, self.night), "66.00")
        self.assertEqual(
            self._price(self.single, self.ota_pricelist, self.night), "70.00"
        )

    def test_a_new_price_of_the_base_reaches_every_derived_room_type(self):
        self._new_price_of_the_double(135)

        # 135 - 22 % = 105.3: 105 in whole amounts.
        self.assertEqual(self._price(self.studio, self.pricelist, self.night), "105.00")
        self.assertEqual(
            self._price(self.studio, self.ota_pricelist, self.night), "109.00"
        )
        self.assertEqual(
            self._price(self.room_type, self.ota_pricelist, self.night), "143.00"
        )
        # Two levels down: 105 - 15 % = 89.25, and 109 - 15 % = 92.65.
        self.assertEqual(self._price(self.single, self.pricelist, self.night), "89.00")
        self.assertEqual(
            self._price(self.single, self.ota_pricelist, self.night), "93.00"
        )
        # The night after keeps its price.
        self.assertEqual(
            self._price(self.studio, self.ota_pricelist, self._days(1)), "82.00"
        )

    def test_a_new_percentage_reaches_both_pricelists_on_every_night(self):
        self.studio.price_derivation_value = -14
        self._publish()

        for night in (self.first, self.night, self.last):
            self.assertEqual(self._price(self.studio, self.pricelist, night), "86.00")
            self.assertEqual(
                self._price(self.studio, self.ota_pricelist, night), "90.00"
            )
            # 90 - 15 % = 76.5: a half goes up, to 77.
            self.assertEqual(
                self._price(self.single, self.ota_pricelist, night), "77.00"
            )

    def test_a_new_rounding_reaches_both_pricelists(self):
        self.studio.price_derivation_rounding = 5
        self._publish()

        # 78 to a multiple of 5 is 80.
        self.assertEqual(self._price(self.studio, self.pricelist, self.night), "80.00")
        self.assertEqual(
            self._price(self.studio, self.ota_pricelist, self.night), "84.00"
        )

    def test_unlinking_the_base_prices_the_studio_by_its_list_price(self):
        """With no item of its own in the pricelist, the Studio goes from its
        base to the list price of its product, and the Single with it."""
        self.studio.product_id.product_tmpl_id.list_price = 60
        self._publish()
        self.assertEqual(self._price(self.studio, self.pricelist, self.night), "78.00")

        self.studio.price_base_room_type_id = False
        self._publish()

        for night in (self.first, self.night, self.last):
            self.assertEqual(self._price(self.studio, self.pricelist, night), "60.00")
            self.assertEqual(
                self._price(self.studio, self.ota_pricelist, night), "64.00"
            )
            # 60 - 15 % = 51, and 64 - 15 % = 54.4.
            self.assertEqual(self._price(self.single, self.pricelist, night), "51.00")
            self.assertEqual(
                self._price(self.single, self.ota_pricelist, night), "54.00"
            )


@tagged("post_install", "-at_install")
class TestChannexDerivedRoomTypesThroughGenericRules(ChannexDerivedRoomTypesCase):
    """Sold through a pricelist priced from the first one by a rule for every
    product: Plus PL = the pricelist + 12 %. A room type deriving its price
    there answers to no generic rule: it is priced from its base there."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.plus_pricelist = cls._pricelist("Plus PL", cls._percentage(12))

    def setUp(self):
        super().setUp()
        self._sell(self.plus_pricelist)

    def test_a_new_price_of_the_base_reaches_every_derived_room_type(self):
        # 100 + 12 % = 112; 112 - 22 % = 87.36; 87 - 15 % = 73.95.
        self.assertEqual(
            self._price(self.studio, self.plus_pricelist, self.night), "87.00"
        )
        self.assertEqual(
            self._price(self.single, self.plus_pricelist, self.night), "74.00"
        )

        self._new_price_of_the_double(150)

        # 150 + 12 % = 168; 168 - 22 % = 131.04; 131 - 15 % = 111.35.
        self.assertEqual(
            self._price(self.room_type, self.plus_pricelist, self.night), "168.00"
        )
        self.assertEqual(
            self._price(self.studio, self.plus_pricelist, self.night), "131.00"
        )
        self.assertEqual(
            self._price(self.single, self.plus_pricelist, self.night), "111.00"
        )

    def test_a_derivation_limited_to_some_pricelists_still_follows_the_base(self):
        """Derived in the Plus pricelist only: the generic rule of that one is
        still skipped, and a new price of the base still reaches it there."""
        self.studio.price_derivation_pricelist_ids = [(6, 0, self.plus_pricelist.ids)]
        self._publish()

        self._new_price_of_the_double(150)

        self.assertEqual(
            self._price(self.studio, self.plus_pricelist, self.night), "131.00"
        )
        self.assertEqual(
            self._price(self.single, self.plus_pricelist, self.night), "111.00"
        )


@tagged("post_install", "-at_install")
class TestChannexDerivedRoomTypesThroughAChain(ChannexDerivedRoomTypesCase):
    """Two levels of pricelists, the middle one not on Channex: Mid PL = the
    pricelist - 8 %, then Top PL = Mid PL + 6 for the Double and + 3 for the
    Studio, and Top2 PL = Mid PL + 6 for the Double only, where the Studio is
    priced from the Double."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.mid_pricelist = cls._pricelist("Mid PL", cls._percentage(-8))
        cls.top_pricelist = cls._pricelist(
            "Top PL",
            cls._surcharge(cls.room_type, 6, cls.mid_pricelist),
            cls._surcharge(cls.studio, 3, cls.mid_pricelist),
        )
        cls.top2_pricelist = cls._pricelist(
            "Top2 PL", cls._surcharge(cls.room_type, 6, cls.mid_pricelist)
        )

    def setUp(self):
        super().setUp()
        self._sell(self.top_pricelist, self.top2_pricelist)

    def test_a_new_price_of_the_base_reaches_both_ends_of_the_chain(self):
        # Mid: Double 92, Studio 92 - 22 % = 71.76, so 72. Top: Double 98,
        # Studio 75, Single 75 - 15 % = 63.75. Top2: Double 98, Studio
        # 98 - 22 % = 76.44, Single 76 - 15 % = 64.6.
        self.assertEqual(
            self._price(self.studio, self.top_pricelist, self.night), "75.00"
        )
        self.assertEqual(
            self._price(self.single, self.top_pricelist, self.night), "64.00"
        )
        self.assertEqual(
            self._price(self.studio, self.top2_pricelist, self.night), "76.00"
        )
        self.assertEqual(
            self._price(self.single, self.top2_pricelist, self.night), "65.00"
        )

        self._new_price_of_the_double(150)

        # Mid: Double 138, Studio 107.64, so 108. Top: Double 144, Studio 111,
        # Single 94.35. Top2: Double 144, Studio 112.32, Single 112 - 15 % =
        # 95.2.
        for pricelist in (self.top_pricelist, self.top2_pricelist):
            self.assertEqual(
                self._price(self.room_type, pricelist, self.night), "144.00"
            )
        self.assertEqual(
            self._price(self.studio, self.top_pricelist, self.night), "111.00"
        )
        self.assertEqual(
            self._price(self.single, self.top_pricelist, self.night), "94.00"
        )
        self.assertEqual(
            self._price(self.studio, self.top2_pricelist, self.night), "112.00"
        )
        self.assertEqual(
            self._price(self.single, self.top2_pricelist, self.night), "95.00"
        )

    def test_a_new_percentage_reaches_both_ends_of_the_chain(self):
        self.studio.price_derivation_value = -30
        self._publish()

        # Mid: Studio 92 - 30 % = 64.4, so 64. Top: Studio 67, Single 56.95.
        # Top2: Studio 98 - 30 % = 68.6, so 69, Single 58.65.
        self.assertEqual(
            self._price(self.studio, self.top_pricelist, self.night), "67.00"
        )
        self.assertEqual(
            self._price(self.single, self.top_pricelist, self.night), "57.00"
        )
        self.assertEqual(
            self._price(self.studio, self.top2_pricelist, self.night), "69.00"
        )
        self.assertEqual(
            self._price(self.single, self.top2_pricelist, self.night), "59.00"
        )
