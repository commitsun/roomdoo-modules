# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import base64
import io
import json
from datetime import date, datetime, time, timedelta
from unittest.mock import patch

import pytz
from PIL import Image

from odoo.tests import tagged

from odoo.addons.pms_fastapi_booking_engine.routers import (
    availability as availability_module,
)
from odoo.addons.pms_fastapi_booking_engine.routers.availability import (
    AvailabilitySearch,
    OfferOption,
    RoomTypeOption,
)

from .common import BookingEngineCase


@tagged("post_install", "-at_install")
class TestAvailability(BookingEngineCase):
    def test_stay_and_rate_plans(self):
        response = self._get_availability()

        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(
            data["stay"],
            {
                "checkIn": self.check_in.isoformat(),
                "checkOut": self.check_out.isoformat(),
                "nights": 2,
                "adults": 2,
                "children": 0,
                "rooms": 1,
                "checkInFrom": "14:00",
                "checkOutUntil": "12:00",
            },
        )
        flexible, non_refundable = data["ratePlans"]
        self.assertEqual(flexible["id"], str(self.pricelist_flexible.id))
        self.assertEqual(flexible["name"], "Flexible")
        self.assertEqual(flexible["cancellation"]["type"], "free")
        deadline = pytz.timezone("Europe/Madrid").localize(
            datetime.combine(self.check_in - timedelta(days=2), time(23, 59, 59))
        )
        self.assertEqual(
            datetime.fromisoformat(flexible["cancellation"]["freeUntil"]), deadline
        )
        self.assertEqual(
            flexible["cancellation"]["penalty"],
            {"percent": 100.0, "appliesTo": "firstNight", "nights": None},
        )
        self.assertEqual(
            flexible["cancellation"]["noShowPenalty"],
            {"percent": 100.0, "appliesTo": "allNights", "nights": None},
        )
        self.assertEqual(non_refundable["id"], str(self.pricelist_non_refundable.id))
        self.assertEqual(
            non_refundable["cancellation"],
            {
                "type": "nonRefundable",
                "freeUntil": None,
                "penalty": {"percent": 100.0, "appliesTo": "allNights", "nights": None},
                "noShowPenalty": {
                    "percent": 100.0,
                    "appliesTo": "allNights",
                    "nights": None,
                },
            },
        )

    def test_room_types_and_offers(self):
        response = self._get_availability()

        room_types = response.json()["roomTypes"]
        # The suite has no price in any rate
        self.assertEqual(
            [room_type["id"] for room_type in room_types],
            [str(self.double.id), str(self.single.id), str(self.triple.id)],
        )
        double = room_types[0]
        self.assertEqual(double["name"], "Double")
        self.assertEqual(double["capacity"], 2)
        self.assertEqual(double["availableUnits"], 2)
        self.assertEqual(double["photos"], [])
        self.assertIsNone(double["sizeM2"])
        self.assertIsNone(double["beds"])
        flexible, non_refundable = (
            self.pricelist_flexible,
            self.pricelist_non_refundable,
        )
        board = self.double_breakfast
        # Room 100/night, breakfast 8 per guest and morning, tourist tax 1.5
        # per adult and night; the non refundable room is 10% cheaper.
        self.assertEqual(
            [(offer["id"], offer["price"]["total"]) for offer in double["offers"]],
            [
                (self._offer_id(non_refundable, self.double), 186.0),
                (self._offer_id(flexible, self.double), 206.0),
                (self._offer_id(non_refundable, self.double, board), 218.0),
                (self._offer_id(flexible, self.double, board), 238.0),
            ],
        )
        offer = double["offers"][1]
        self.assertEqual(offer["ratePlanId"], str(flexible.id))
        self.assertEqual(offer["boardCode"], "RO")
        self.assertEqual(offer["maxQuantity"], 2)
        self.assertEqual(offer["unitsLeft"], 2)
        self.assertEqual(offer["includedServices"], [])
        self.assertEqual(
            offer["price"],
            {
                "total": 206.0,
                "original": None,
                "perNight": 103.0,
                "currency": flexible.currency_id.name,
                "discount": None,
            },
        )
        self.assertEqual(double["offers"][3]["boardCode"], "AD")

    def test_discount_on_the_dearest_rate_with_the_same_board(self):
        response = self._get_availability()

        prices = {
            offer["id"]: offer["price"]
            for offer in self._room_type(response, self.double)["offers"]
        }
        flexible, non_refundable = (
            self.pricelist_flexible,
            self.pricelist_non_refundable,
        )
        board = self.double_breakfast
        # Each non refundable offer is a saving on the flexible one with the
        # same board, which carries no discount.
        self.assertEqual(
            prices[self._offer_id(non_refundable, self.double)],
            {
                "total": 186.0,
                "original": 206.0,
                "perNight": 93.0,
                "currency": flexible.currency_id.name,
                "discount": {"label": "Saving on Flexible", "percent": 9.7},
            },
        )
        with_board = prices[self._offer_id(non_refundable, self.double, board)]
        self.assertEqual(with_board["original"], 238.0)
        self.assertEqual(
            with_board["discount"], {"label": "Saving on Flexible", "percent": 8.4}
        )
        for offer_id in (
            self._offer_id(flexible, self.double),
            self._offer_id(flexible, self.double, board),
        ):
            self.assertIsNone(prices[offer_id]["original"])
            self.assertIsNone(prices[offer_id]["discount"])

    def test_original_price_rounded_for_json(self):
        helper = self.env["pms_booking_engine.availability_router.helper"].new()
        search = AvailabilitySearch(
            pms_property=self.pms_property,
            check_in=self.check_in,
            check_out=self.check_out,
            adults=2,
            children=0,
            rooms=1,
            today=date.today(),
        )
        currency = self.pricelist_flexible.currency_id

        # What currency.round() can return for 100.57
        price = helper._to_price(search, currency, 90.51, 10057 * 0.01)

        self.assertEqual(json.dumps(price.model_dump()["original"]), "100.57")

    def _create_board(self, name, code=None, **values):
        return self.env["product.template"].create(
            {
                "name": name,
                "default_code": code,
                "type": "service",
                "is_board_service": True,
                "per_day": True,
                "per_person": True,
                "consumed_on": "after",
                "taxes_id": [(6, 0, [])],
                **values,
            }
        )

    def test_discount_compares_the_same_board_service(self):
        # A half board only the non refundable rate sells
        half_board = self._create_board("Half board", "MP", list_price=20.0)
        self.pricelist_non_refundable.board_service_ids = [(4, half_board.id)]

        response = self._get_availability()

        prices = {
            offer["id"]: offer["price"]
            for offer in self._room_type(response, self.double)["offers"]
        }
        # Nothing to compare it with: no discount
        price = prices[
            self._offer_id(self.pricelist_non_refundable, self.double, half_board)
        ]
        self.assertIsNone(price["original"])
        self.assertIsNone(price["discount"])
        # The breakfast keeps comparing with the flexible breakfast
        price = prices[
            self._offer_id(
                self.pricelist_non_refundable, self.double, self.board_breakfast
            )
        ]
        self.assertEqual(price["original"], 238.0)

    def test_included_services_from_the_board(self):
        # A half board with a variant for adults and another for children,
        # each with its price: the code is on the variants
        guest = self.env.ref("pms.product_attribute_board_guest")
        adult = self.env.ref("pms.product_attribute_value_board_guest_adult")
        child = self.env.ref("pms.product_attribute_value_board_guest_child")
        half_board = self._create_board(
            "Half board",
            attribute_line_ids=[
                (
                    0,
                    0,
                    {
                        "attribute_id": guest.id,
                        "value_ids": [(6, 0, (adult | child).ids)],
                    },
                )
            ],
        )
        variants = half_board.product_variant_ids
        variants.write({"default_code": "MP"})
        for guest_type, price in (("adults", 20.0), ("children", 10.0)):
            self.env["product.pricelist.item"].create(
                {
                    "pricelist_id": self.pricelist_flexible.id,
                    "applied_on": "0_product_variant",
                    "product_id": variants.filtered(
                        lambda variant, guest_type=guest_type: (
                            variant.board_guest_type == guest_type
                        )
                    ).id,
                    "compute_price": "fixed",
                    "fixed_price": price,
                }
            )
        self.pricelist_flexible.board_service_ids = [(4, half_board.id)]
        offer_id = self._offer_id(self.pricelist_flexible, self.double, half_board)

        response = self._get_availability(adults=1, children=1)

        offer = next(
            offer
            for offer in self._room_type(response, self.double)["offers"]
            if offer["id"] == offer_id
        )
        self.assertEqual(offer["boardCode"], "MP")
        # Listed once, though adults and children consume a variant each
        self.assertEqual(
            offer["includedServices"], [{"code": "MP", "label": "Half board"}]
        )
        # Room 200, half board 20 for the adult and 10 for the child every
        # morning, tourist tax of the adult
        self.assertEqual(offer["price"]["total"], 263.0)
        self.assertEqual(
            self._room_type(response, self.double)["offers"][0]["includedServices"],
            [],
        )

    def test_units_left_only_when_few(self):
        response = self._get_availability()

        double = self._room_type(response, self.double)
        self.assertEqual({offer["unitsLeft"] for offer in double["offers"]}, {2})

        # Up to three units left carry the warning; from four on, none
        for number, units_left in ((3, 3), (4, None)):
            self.env["pms.room"].create(
                {
                    "name": f"Double {number}",
                    "pms_property_id": self.pms_property.id,
                    "room_type_id": self.double.id,
                    "capacity": 2,
                }
            )
            response = self._get_availability()

            offers = self._room_type(response, self.double)["offers"]
            self.assertEqual({offer["maxQuantity"] for offer in offers}, {number})
            self.assertEqual({offer["unitsLeft"] for offer in offers}, {units_left})

    def test_unit_priced_up_to_its_capacity(self):
        response = self._get_availability(adults=2, children=1)

        # The single takes one adult and the triple the whole party, whose
        # child has breakfast but no tourist tax.
        flexible, non_refundable = (
            self.pricelist_flexible,
            self.pricelist_non_refundable,
        )
        self.assertEqual(
            self._offer_totals(self._room_type(response, self.single)),
            {
                self._offer_id(flexible, self.single): 123.0,
                self._offer_id(non_refundable, self.single): 111.0,
                self._offer_id(flexible, self.single, self.board_breakfast): 139.0,
                self._offer_id(
                    non_refundable, self.single, self.board_breakfast
                ): 127.0,
            },
        )
        triple = self._offer_totals(self._room_type(response, self.triple))
        self.assertEqual(
            triple[
                self._offer_id(
                    self.pricelist_flexible, self.triple, self.triple_breakfast
                )
            ],
            314.0,
        )

    def test_recommended_one_room(self):
        response = self._get_availability()

        self.assertEqual(
            response.json()["recommended"],
            {
                "coversPeople": 2,
                "items": [
                    {
                        "roomTypeId": str(self.double.id),
                        "offerId": self._offer_id(
                            self.pricelist_non_refundable, self.double
                        ),
                        "quantity": 1,
                    }
                ],
                "price": {
                    "total": 186.0,
                    "original": None,
                    "perNight": 93.0,
                    "currency": self.pricelist_flexible.currency_id.name,
                    "discount": None,
                },
            },
        )

    def test_recommended_combines_room_types(self):
        response = self._get_availability(adults=3, rooms=2)

        recommended = response.json()["recommended"]
        # Double and single leave no spare bed: priced with two adults and one
        self.assertEqual(
            recommended["items"],
            [
                {
                    "roomTypeId": str(self.double.id),
                    "offerId": self._offer_id(
                        self.pricelist_non_refundable, self.double
                    ),
                    "quantity": 1,
                },
                {
                    "roomTypeId": str(self.single.id),
                    "offerId": self._offer_id(
                        self.pricelist_non_refundable, self.single
                    ),
                    "quantity": 1,
                },
            ],
        )
        self.assertEqual(recommended["coversPeople"], 3)
        self.assertEqual(recommended["price"]["total"], 297.0)

    def test_recommended_with_child_needs_a_bigger_room(self):
        response = self._get_availability(adults=2, children=1)

        recommended = response.json()["recommended"]
        self.assertEqual(
            recommended["items"],
            [
                {
                    "roomTypeId": str(self.triple.id),
                    "offerId": self._offer_id(
                        self.pricelist_non_refundable, self.triple
                    ),
                    "quantity": 1,
                }
            ],
        )
        self.assertEqual(recommended["price"]["total"], 240.0)

    def test_recommended_disabled(self):
        self.pms_property.booking_engine_show_recommended = False

        response = self._get_availability()

        self.assertIsNone(response.json()["recommended"])
        self.assertTrue(response.json()["roomTypes"])

    def test_units_free_the_whole_stay(self):
        double_1, double_2 = self.double.room_ids
        self._occupy(double_1, self.check_in, self.check_out)

        response = self._get_availability()

        self.assertEqual(self._room_type(response, self.double)["availableUnits"], 1)

    def test_units_free_only_some_nights_are_not_sold(self):
        double_1, double_2 = self.double.room_ids
        self._occupy(double_1, self.check_in, self.check_in + timedelta(days=1))
        self._occupy(double_2, self.check_in + timedelta(days=1), self.check_out)

        response = self._get_availability()

        self.assertIsNone(self._room_type(response, self.double))

    def test_closed_plan_hides_its_rate(self):
        self.env["pms.availability.plan.rule"].create(
            {
                "availability_plan_id": self.plan_non_refundable.id,
                "room_type_id": self.double.id,
                "pms_property_id": self.pms_property.id,
                "date_from": self.check_in,
                "date_to": self.check_in,
                "closed": True,
            }
        )

        response = self._get_availability()

        double = self._room_type(response, self.double)
        self.assertEqual(
            {offer["ratePlanId"] for offer in double["offers"]},
            {str(self.pricelist_flexible.id)},
        )

    def test_closed_range_covering_the_stay_hides_its_rate(self):
        # One rule for a whole season, from before the stay to after it
        self.env["pms.availability.plan.rule"].create(
            {
                "availability_plan_id": self.plan_flexible.id,
                "room_type_id": self.double.id,
                "pms_property_id": self.pms_property.id,
                "date_from": self.check_in - timedelta(days=20),
                "date_to": self.check_out + timedelta(days=20),
                "closed": True,
            }
        )

        response = self._get_availability()

        double = self._room_type(response, self.double)
        self.assertEqual(
            {offer["ratePlanId"] for offer in double["offers"]},
            {str(self.pricelist_non_refundable.id)},
        )
        # Other room types keep the rate
        single = self._room_type(response, self.single)
        self.assertIn(
            str(self.pricelist_flexible.id),
            {offer["ratePlanId"] for offer in single["offers"]},
        )

    def test_min_stay_hides_the_rate(self):
        self.env["pms.availability.plan.rule"].create(
            {
                "availability_plan_id": self.plan_flexible.id,
                "room_type_id": self.double.id,
                "pms_property_id": self.pms_property.id,
                "date_from": self.check_in,
                "date_to": self.check_in,
                "min_stay": 3,
            }
        )

        response = self._get_availability()

        double = self._room_type(response, self.double)
        self.assertEqual(
            {offer["ratePlanId"] for offer in double["offers"]},
            {str(self.pricelist_non_refundable.id)},
        )

    def _put_on_sale(self, room_type, channel=None, night=None, **limits):
        return self.env["pms.inventory.rule"].create(
            {
                "pms_property_id": self.pms_property.id,
                "room_type_id": room_type.id,
                "sale_channel_id": channel.id if channel else False,
                "date_from": night or self.check_in,
                "date_to": night or self.check_in,
                **limits,
            }
        )

    def test_max_avail_of_the_engine_channel_limits_the_offers(self):
        self._put_on_sale(
            self.double,
            channel=self.engine_channel,
            night=self.check_in + timedelta(days=1),
            max_avail=1,
        )

        response = self._get_availability()

        double = self._room_type(response, self.double)
        self.assertEqual(double["availableUnits"], 2)
        # What the property puts on sale is the same whatever the rate
        self.assertEqual({offer["maxQuantity"] for offer in double["offers"]}, {1})

    def test_inventory_of_another_channel_does_not_limit(self):
        self._put_on_sale(self.double, channel=self.door_channel, max_avail=0)

        response = self._get_availability()

        double = self._room_type(response, self.double)
        self.assertEqual({offer["maxQuantity"] for offer in double["offers"]}, {2})

    def test_general_inventory_closed_hides_the_room_type(self):
        self._put_on_sale(self.double, max_avail=0)

        response = self._get_availability()

        self.assertIsNone(self._room_type(response, self.double))

    def test_quota_of_the_engine_channel_discounts_its_sales(self):
        self._put_on_sale(self.double, channel=self.engine_channel, quota=2)
        self.env["pms.reservation"].create(
            {
                "pms_property_id": self.pms_property.id,
                "room_type_id": self.double.id,
                "checkin": self.check_in,
                "checkout": self.check_out,
                "partner_id": self.guest.id,
                "adults": 1,
                "pricelist_id": self.pricelist_flexible.id,
                "sale_channel_origin_id": self.engine_channel.id,
            }
        )

        response = self._get_availability()

        # One double free and one left of the quota of the channel
        double = self._room_type(response, self.double)
        self.assertEqual(double["availableUnits"], 1)
        self.assertEqual({offer["maxQuantity"] for offer in double["offers"]}, {1})

    def test_legacy_inventory_per_availability_plan(self):
        # A database that keeps the inventory per availability plan, as before
        # the inventory rules: the plan of the rate decides the nights it has
        # a row for
        if "pms.availability.plan.inventory" not in self.env:
            self.skipTest("No inventory per availability plan")
        self.env["pms.availability.plan.inventory"].create(
            {
                "availability_plan_id": self.plan_non_refundable.id,
                "pms_property_id": self.pms_property.id,
                "room_type_id": self.double.id,
                "date": self.check_in,
                "quota": 1,
            }
        )

        response = self._get_availability()

        double = self._room_type(response, self.double)
        self.assertEqual(
            {offer["ratePlanId"]: offer["maxQuantity"] for offer in double["offers"]},
            {
                str(self.pricelist_flexible.id): 2,
                str(self.pricelist_non_refundable.id): 1,
            },
        )

    def test_board_not_sold_by_the_pricelist(self):
        self.pricelist_flexible.board_service_ids = [(3, self.board_breakfast.id)]

        response = self._get_availability()

        double = self._room_type(response, self.double)
        self.assertEqual(
            {(offer["ratePlanId"], offer["boardCode"]) for offer in double["offers"]},
            {
                (str(self.pricelist_flexible.id), "RO"),
                (str(self.pricelist_non_refundable.id), "RO"),
                (str(self.pricelist_non_refundable.id), "AD"),
            },
        )

    def test_board_closed_by_the_availability_plan(self):
        self.env["pms.availability.plan.board.rule"].create(
            {
                "availability_plan_id": self.plan_non_refundable.id,
                "pms_property_id": self.pms_property.id,
                "board_service_id": self.board_breakfast.id,
                "date_from": self.check_in + timedelta(days=1),
                "date_to": self.check_in + timedelta(days=1),
                "closed": True,
            }
        )

        response = self._get_availability()

        double = self._room_type(response, self.double)
        self.assertEqual(
            {(offer["ratePlanId"], offer["boardCode"]) for offer in double["offers"]},
            {
                (str(self.pricelist_flexible.id), "RO"),
                (str(self.pricelist_flexible.id), "AD"),
                (str(self.pricelist_non_refundable.id), "RO"),
            },
        )

    def test_room_only_offered_only_when_the_pricelist_sells_it(self):
        self.pricelist_non_refundable.write(
            {
                "default_board_service_id": self.board_breakfast.id,
                "board_service_ids": [(6, 0, self.board_breakfast.ids)],
            }
        )

        response = self._get_availability()

        double = self._room_type(response, self.double)
        self.assertEqual(
            {(offer["ratePlanId"], offer["boardCode"]) for offer in double["offers"]},
            {
                (str(self.pricelist_flexible.id), "RO"),
                (str(self.pricelist_flexible.id), "AD"),
                (str(self.pricelist_non_refundable.id), "AD"),
            },
        )

    def test_board_without_code_is_not_offered(self):
        self.board_breakfast.default_code = False

        response = self._get_availability()

        double = self._room_type(response, self.double)
        self.assertEqual({offer["boardCode"] for offer in double["offers"]}, {"RO"})

    def test_room_type_with_a_derived_price(self):
        # A double for single use: the price of the double less 20%, with no
        # item of its own in any rate
        single_use = self._create_room_type(
            self.double.class_id, "Single use", "BE_DUI", 2, 1
        )
        single_use.write(
            {
                "price_base_room_type_id": self.double.id,
                "price_derivation_type": "percent",
                "price_derivation_value": -20.0,
            }
        )

        response = self._get_availability(adults=1)

        totals = self._offer_totals(self._room_type(response, single_use))
        # 80 a night in the flexible rate, 72 in the non refundable one; the
        # tourist tax of one adult
        self.assertEqual(
            totals[self._offer_id(self.pricelist_flexible, single_use)], 163.0
        )
        self.assertEqual(
            totals[self._offer_id(self.pricelist_non_refundable, single_use)], 147.0
        )

    def test_only_pricelists_published_for_the_property(self):
        other_property = self.env["pms.property"].create(
            {
                "name": "Other hotel",
                "company_id": self.env.company.id,
                "default_pricelist_id": self.pricelist_flexible.id,
            }
        )
        self.pricelist_non_refundable.pms_property_ids = other_property

        response = self._get_availability()

        self.assertEqual(
            [rate["id"] for rate in response.json()["ratePlans"]],
            [str(self.pricelist_flexible.id)],
        )

    def test_taxes_not_included_in_the_price_are_added(self):
        country = self.env.ref("base.es")
        tax = self.env["account.tax"].create(
            {
                "name": "VAT 10% excluded",
                "amount": 10.0,
                "amount_type": "percent",
                "type_tax_use": "sale",
                "price_include": False,
                "company_id": self.env.company.id,
                "country_id": country.id,
                "tax_group_id": self.env["account.tax.group"]
                .create({"name": "VAT 10%", "country_id": country.id})
                .id,
            }
        )
        self.double.taxes_id = tax

        response = self._get_availability()

        totals = self._offer_totals(self._room_type(response, self.double))
        self.assertEqual(
            totals[self._offer_id(self.pricelist_flexible, self.double)], 226.0
        )

    def test_free_cancellation_already_over(self):
        check_in = date.today() + timedelta(days=1)

        response = self._get_availability(
            checkIn=check_in.isoformat(),
            checkOut=(check_in + timedelta(days=2)).isoformat(),
        )

        flexible = response.json()["ratePlans"][0]
        self.assertEqual(flexible["cancellation"]["type"], "nonRefundable")
        self.assertIsNone(flexible["cancellation"]["freeUntil"])

    def test_photos_and_size_of_the_property(self):
        other_property = self.env["pms.property"].create(
            {
                "name": "Other hotel",
                "company_id": self.env.company.id,
                "default_pricelist_id": self.pricelist_flexible.id,
            }
        )
        # The double is shared with another hotel, which has its own photos
        self.double.pms_property_ids = self.pms_property | other_property
        Images = self.env["pms.room.type.image"]

        def create_image(sequence, pms_property):
            return Images.create(
                {
                    "room_type_id": self.double.id,
                    "pms_property_id": pms_property.id,
                    "sequence": sequence,
                    "image_1920": base64.b64encode(self._png()),
                }
            )

        common = create_image(20, self.env["pms.property"])
        own = create_image(10, self.pms_property)
        create_image(5, other_property)
        double_1, double_2 = self.double.room_ids
        double_1.size_m2 = 18.0
        double_2.size_m2 = 16.0

        double = self._room_type(self._get_availability(), self.double)

        base_url = self.pms_property.get_base_url()
        self.assertEqual(len(double["photos"]), 2)
        for url, image in zip(double["photos"], own | common, strict=True):
            self.assertTrue(
                url.startswith(
                    f"{base_url}/web/image/pms.room.type.image/{image.id}/image_1024"
                    "?unique="
                ),
                url,
            )
        self.assertEqual(double["sizeM2"], 16.0)
        # The single has neither photos nor size
        single = self._room_type(self._get_availability(), self.single)
        self.assertEqual(single["photos"], [])
        self.assertIsNone(single["sizeM2"])

    def test_photos_readable_without_session(self):
        image = self.env["pms.room.type.image"].create(
            {
                "room_type_id": self.double.id,
                "pms_property_id": self.pms_property.id,
                "image_1920": base64.b64encode(self._png()),
            }
        )
        public_image = image.with_user(self.env.ref("base.public_user"))

        public_image.check_access_rights("read")
        public_image.check_access_rule("read")
        self.assertTrue(public_image.image_1024)

    @staticmethod
    def _png():
        buffer = io.BytesIO()
        Image.new("RGB", (8, 8), "blue").save(buffer, "PNG")
        return buffer.getvalue()

    def test_without_cancellation_rule_free_until_check_in(self):
        self.pricelist_flexible.cancelation_rule_id = False

        response = self._get_availability()

        flexible = response.json()["ratePlans"][0]
        deadline = pytz.timezone("Europe/Madrid").localize(
            datetime.combine(self.check_in, time(23, 59, 59))
        )
        self.assertEqual(flexible["cancellation"]["type"], "free")
        self.assertEqual(
            datetime.fromisoformat(flexible["cancellation"]["freeUntil"]), deadline
        )

    def test_board_product_not_per_day_billed_once(self):
        # A welcome drink per person, served on arrival: pms.service bills one
        board = self.env["product.template"].create(
            {
                "name": "Welcome drink",
                "default_code": "WD",
                "type": "service",
                "is_board_service": True,
                "list_price": 5.0,
                "per_day": False,
                "per_person": True,
                "consumed_on": "checkin",
                "taxes_id": [(6, 0, [])],
            }
        )
        self.pricelist_flexible.board_service_ids = [(4, board.id)]

        response = self._get_availability()

        totals = self._offer_totals(self._room_type(response, self.double))
        offer_id = self._offer_id(self.pricelist_flexible, self.double, board)
        self.assertEqual(totals[offer_id], 211.0)

    def test_board_price_from_a_pricelist_item(self):
        self.env["product.pricelist.item"].create(
            {
                "pricelist_id": self.pricelist_flexible.id,
                "applied_on": "0_product_variant",
                "product_id": self.breakfast.id,
                "compute_price": "fixed",
                "fixed_price": 9.0,
            }
        )

        response = self._get_availability()

        totals = self._offer_totals(self._room_type(response, self.double))
        board = self.double_breakfast
        # The flexible rate sells breakfast at 9; the other one keeps the 8
        # of the board
        flexible = self._offer_id(self.pricelist_flexible, self.double, board)
        non_refundable = self._offer_id(
            self.pricelist_non_refundable, self.double, board
        )
        self.assertEqual(totals[flexible], 242.0)
        self.assertEqual(totals[non_refundable], 218.0)

    def test_taxes_computed_like_the_folio(self):
        self.pricelist_flexible.item_ids.filtered(
            lambda item: item.product_id == self.double.product_id
        ).fixed_price = 45.45
        country = self.env.ref("base.es")
        self.double.taxes_id = self.env["account.tax"].create(
            {
                "name": "VAT 10% excluded",
                "amount": 10.0,
                "amount_type": "percent",
                "type_tax_use": "sale",
                "price_include": False,
                "company_id": self.env.company.id,
                "country_id": country.id,
                "tax_group_id": self.env["account.tax.group"]
                .create({"name": "VAT 10%", "country_id": country.id})
                .id,
            }
        )

        response = self._get_availability()

        # The folio groups both nights in one line: 90.90 + 9.09, not twice
        # 45.45 + 4.55; then the tourist tax
        totals = self._offer_totals(self._room_type(response, self.double))
        self.assertEqual(
            totals[self._offer_id(self.pricelist_flexible, self.double)], 105.99
        )

    def test_recommended_respects_the_inventory_on_sale(self):
        for room in self.single.room_ids | self.triple.room_ids:
            self._occupy(room, self.check_in, self.check_out)
        # The engine can sell one double, whatever the rate
        self._put_on_sale(self.double, channel=self.engine_channel, max_avail=1)

        response = self._get_availability(adults=4, rooms=2)

        # Each offer can sell one double, but they share the inventory: two
        # doubles cannot be recommended
        self.assertIsNone(response.json()["recommended"])

    def test_recommended_never_shares_a_room_with_its_parent(self):
        room_class = self.double.class_id
        dorm = self._create_room_type(room_class, "Dorm", "BE_DRM", 4, 1)
        bed = self._create_room_type(room_class, "Bed", "BE_BED", 1, 0)
        for number in range(1, 5):
            self.env["pms.room"].create(
                {
                    "name": f"Bed {number}",
                    "pms_property_id": self.pms_property.id,
                    "room_type_id": bed.id,
                    "capacity": 1,
                    "parent_id": dorm.room_ids.id,
                }
            )
        for room_type, price in ((dorm, 120.0), (bed, 30.0)):
            self.env["product.pricelist.item"].create(
                {
                    "pricelist_id": self.pricelist_flexible.id,
                    "applied_on": "0_product_variant",
                    "product_id": room_type.product_id.id,
                    "compute_price": "fixed",
                    "fixed_price": price,
                }
            )
        for room in (self.double | self.single | self.triple).room_ids:
            self._occupy(room, self.check_in, self.check_out)

        response = self._get_availability(adults=3, rooms=2)

        # The dorm and one of its beds are both free, but booking the dorm
        # takes its beds: they cannot go together
        self.assertEqual(self._room_type(response, dorm)["availableUnits"], 1)
        self.assertEqual(self._room_type(response, bed)["availableUnits"], 4)
        self.assertIsNone(response.json()["recommended"])
        # Two beds of the same dorm do go together
        two_beds = self._get_availability(adults=2, rooms=2).json()["recommended"]
        self.assertEqual(
            [(item["roomTypeId"], item["quantity"]) for item in two_beds["items"]],
            [(str(bed.id), 2)],
        )

    def test_recommended_among_the_cheapest_room_types(self):
        # A second, dearer room type for two
        deluxe = self._create_room_type(self.double.class_id, "Deluxe", "BE_DLX", 2, 1)
        self.env["product.pricelist.item"].create(
            {
                "pricelist_id": self.pricelist_flexible.id,
                "applied_on": "0_product_variant",
                "product_id": deluxe.product_id.id,
                "compute_price": "fixed",
                "fixed_price": 150.0,
            }
        )
        module = "odoo.addons.pms_fastapi_booking_engine.routers.availability"

        with (
            patch(f"{module}.MAX_RECOMMENDATION_COMBINATIONS", 2),
            self.assertLogs(module, level="INFO") as logs,
        ):
            response = self._get_availability()

        # The deluxe goes because the double already fills the room, and the
        # triple, the dearest left, so that two room types remain
        self.assertIn("searched among 2 of 4 room types", logs.output[0])
        recommended = response.json()["recommended"]
        self.assertEqual(recommended["items"][0]["roomTypeId"], str(self.double.id))
        self.assertEqual(recommended["price"]["total"], 186.0)

    def test_recommendation_options_keep_what_can_be_sold(self):
        helper = self.env["pms_booking_engine.availability_router.helper"]
        search = AvailabilitySearch(
            pms_property=self.pms_property,
            check_in=self.check_in,
            check_out=self.check_out,
            adults=4,
            children=0,
            rooms=2,
            today=date.today(),
        )

        def option(name, capacity, free_units, max_quantity, amount):
            offer = OfferOption(
                id=name,
                pricelist=self.pricelist_flexible,
                room_type=self.double,
                board=self.env["product.template"],
                max_quantity=max_quantity,
                inventory_limit=None,
            )
            adults, children = helper._get_unit_occupancy(search, capacity)
            search.unit_amounts[(name, adults, children)] = amount
            return RoomTypeOption(
                room_type=self.double,
                capacity=capacity,
                available_units=free_units,
                offers=[offer],
            )

        # The cheapest room type for two has rooms enough, but its rate sells
        # one: the next one stays too, the third goes
        cheap = option("cheap", 2, 5, 1, 100.0)
        second = option("second", 2, 3, 3, 150.0)
        third = option("third", 2, 3, 3, 200.0)
        single = option("single", 1, 3, 3, 60.0)
        options = [cheap, second, third, single]
        module = "odoo.addons.pms_fastapi_booking_engine.routers.availability"

        with patch(f"{module}.MAX_RECOMMENDATION_COMBINATIONS", 6):
            kept = helper._get_recommendation_options(search, options)
        self.assertEqual(kept, [cheap, second, single])

        # Still too many combinations: the dearest goes
        with patch(f"{module}.MAX_RECOMMENDATION_COMBINATIONS", 3):
            kept = helper._get_recommendation_options(search, options)
        self.assertEqual(kept, [cheap, single])

    def test_huge_cancellation_margin_is_non_refundable(self):
        self.flexible_rule.days_intime = 999999

        response = self._get_availability()

        self.assertEqual(response.status_code, 200, response.text)
        cancellation = response.json()["ratePlans"][0]["cancellation"]
        self.assertEqual(cancellation["type"], "nonRefundable")
        self.assertIsNone(cancellation["freeUntil"])

    def test_board_item_with_minimum_quantity(self):
        # The service prices its lines with quantity 0 when it creates them, so
        # an item asking for one unit does not apply
        self.env["product.pricelist.item"].create(
            {
                "pricelist_id": self.pricelist_flexible.id,
                "applied_on": "0_product_variant",
                "product_id": self.breakfast.id,
                "compute_price": "fixed",
                "fixed_price": 9.0,
                "min_quantity": 1,
            }
        )

        response = self._get_availability()

        totals = self._offer_totals(self._room_type(response, self.double))
        offer_id = self._offer_id(
            self.pricelist_flexible, self.double, self.double_breakfast
        )
        self.assertEqual(totals[offer_id], 238.0)

    def test_invalid_parameter_readable_from_another_origin(self):
        self.pms_property.booking_engine_allowed_origins = "https://www.hotel.example"
        endpoint = self.env.ref(
            "pms_fastapi_booking_engine.fastapi_endpoint_booking_engine"
        )
        app = endpoint._get_app()
        # Like the dispatcher, which leaves the errors to Odoo
        endpoint._clear_fastapi_exception_handlers(app)
        self.default_fastapi_router = None
        query = {
            "checkIn": "2026-02-30",
            "checkOut": self.check_out.isoformat(),
            "adults": 2,
            "children": 0,
            "rooms": 1,
        }

        with self._create_test_client(app=app) as client:
            response = client.get(
                f"/properties/{self.pms_property.id}/availability",
                params=query,
                headers={"Origin": "https://www.hotel.example"},
            )
            missing = client.get(
                f"/properties/{self.pms_property.id}/availability",
                params={"checkIn": self.check_in.isoformat()},
                headers={"Origin": "https://www.hotel.example"},
            )

        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.headers["content-type"], "application/problem+json")
        self.assertEqual(
            response.headers["access-control-allow-origin"], "https://www.hotel.example"
        )
        self.assertEqual(response.json()["type"], "/errors/invalid-parameter")
        self.assertEqual(response.json()["field"], "checkIn")
        self.assertEqual(missing.status_code, 400, missing.text)
        self.assertEqual(
            missing.headers["access-control-allow-origin"], "https://www.hotel.example"
        )

    def test_openapi_schema(self):
        endpoint = self.env.ref(
            "pms_fastapi_booking_engine.fastapi_endpoint_booking_engine"
        )

        # Not published, but still built for the developers of the front
        schema = endpoint._get_app().openapi()

        self.assertIn("/properties/{propertyId}/availability", schema["paths"])
        self.assertIn("AvailabilityResponse", schema["components"]["schemas"])
        self.assertIn("Problem", schema["components"]["schemas"])
        operation = schema["paths"]["/properties/{propertyId}/availability"]["get"]
        self.assertNotIn("422", operation["responses"])
        # Errors are documented with the media type they are sent with, and
        # with room for the members some of them add
        self.assertEqual(
            list(operation["responses"]["404"]["content"]),
            ["application/problem+json"],
        )
        problem = schema["components"]["schemas"]["Problem"]
        self.assertNotEqual(problem.get("additionalProperties"), False)
        # Too many bookings without payment, and when to try again
        too_many = schema["paths"]["/properties/{propertyId}/bookings"]["post"][
            "responses"
        ]["429"]
        self.assertEqual(list(too_many["content"]), ["application/problem+json"])
        self.assertIn("Retry-After", too_many["headers"])

    def test_nothing_available_is_not_an_error(self):
        for room in self.env["pms.room"].search(
            [("pms_property_id", "=", self.pms_property.id)]
        ):
            self._occupy(room, self.check_in, self.check_out)

        response = self._get_availability()

        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["ratePlans"], [])
        self.assertEqual(data["roomTypes"], [])
        self.assertIsNone(data["recommended"])


@tagged("post_install", "-at_install")
@tagged("post_install", "-at_install")
class TestAvailabilityCache(BookingEngineCase):
    def setUp(self):
        super().setUp()
        self.env["ir.config_parameter"].sudo().set_param(
            "pms_fastapi_booking_engine.availability_cache_ttl", 60
        )
        availability_module._availability_cache.clear()
        self.addCleanup(availability_module._availability_cache.clear)
        helper_class = type(self.env["pms_booking_engine.availability_router.helper"])
        compute = helper_class._get_availability_response
        self.computed = []

        def counting(helper, search):
            self.computed.append((search.adults, search.check_in))
            return compute(helper, search)

        patcher = patch.object(helper_class, "_get_availability_response", counting)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_same_search_reuses_the_response(self):
        first = self._get_availability()
        second = self._get_availability()

        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json(), first.json())
        self.assertEqual(len(self.computed), 1)
        self.assertEqual(second.headers["Cache-Control"], "private, max-age=60")
        # Another occupancy is another search
        self._get_availability(adults=1)
        self.assertEqual(len(self.computed), 2)

    def test_a_reservation_of_the_stay_refreshes_it(self):
        self._get_availability()
        self._occupy(self.double.room_ids[0], self.check_in, self.check_out)

        response = self._get_availability()

        self.assertEqual(len(self.computed), 2)
        self.assertEqual(self._room_type(response, self.double)["availableUnits"], 1)

    def test_a_price_change_refreshes_it(self):
        self._get_availability()
        item = self.pricelist_flexible.item_ids.filtered(
            lambda item: item.product_id == self.double.product_id
        )
        item.fixed_price = 110.0
        item.flush_recordset()
        # Written in a later transaction, as in production: within the one of
        # the test, write_date stays the same
        self.env.cr.execute(
            "UPDATE product_pricelist_item "
            "SET write_date = write_date + interval '1 second' WHERE id = %s",
            [item.id],
        )

        response = self._get_availability()

        self.assertEqual(len(self.computed), 2)
        totals = self._offer_totals(self._room_type(response, self.double))
        self.assertEqual(
            totals[self._offer_id(self.pricelist_flexible, self.double)], 226.0
        )

    def test_an_expired_response_is_computed_again(self):
        self._get_availability()
        later = availability_module.monotonic() + 61
        with patch.object(availability_module, "monotonic", return_value=later):
            self._get_availability()

        self.assertEqual(len(self.computed), 2)

    def test_cache_off(self):
        self.env["ir.config_parameter"].sudo().set_param(
            "pms_fastapi_booking_engine.availability_cache_ttl", 0
        )

        self._get_availability()
        response = self._get_availability()

        self.assertEqual(len(self.computed), 2)
        self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_problems_are_not_cached(self):
        response = self._get_availability(rooms=0)

        self.assertEqual(response.status_code, 400)
        self.assertNotIn("Cache-Control", response.headers)
        self.assertFalse(self.computed)


class TestAvailabilityErrors(BookingEngineCase):
    def _assert_problem(self, response, status, error_type, **members):
        self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(response.headers["content-type"], "application/problem+json")
        problem = response.json()
        self.assertEqual(problem["type"], f"/errors/{error_type}")
        self.assertEqual(problem["status"], status)
        for name, value in members.items():
            self.assertEqual(problem[name], value)

    def test_unknown_property(self):
        unknown = self.pms_property.browse(self.pms_property.id + 1000)

        response = self._get_availability(pms_property=unknown)

        self._assert_problem(response, 404, "property-not-found")

    def test_property_not_sold_online(self):
        self.pms_property.booking_engine_sale_channel_id = False

        response = self._get_availability()

        self._assert_problem(response, 404, "property-not-found")

    def test_booking_engine_channel_archived_or_offline(self):
        for values in ({"active": False}, {"is_on_line": False}):
            with self.subTest(values=values):
                self.engine_channel.write(values)

                response = self._get_availability()

                self._assert_problem(response, 404, "property-not-found")
                self.engine_channel.write({"active": True, "is_on_line": True})

    def test_method_not_allowed(self):
        endpoint = self.env.ref(
            "pms_fastapi_booking_engine.fastapi_endpoint_booking_engine"
        )
        app = endpoint._get_app()
        endpoint._clear_fastapi_exception_handlers(app)
        self.default_fastapi_router = None

        with self._create_test_client(app=app) as client:
            response = client.post(f"/properties/{self.pms_property.id}/availability")

        self._assert_problem(response, 405, "method-not-allowed")
        self.assertEqual(response.headers["allow"], "GET")

    def test_check_out_before_check_in(self):
        response = self._get_availability(checkOut=self.check_in.isoformat())

        self._assert_problem(response, 400, "invalid-date-range")

    def test_check_in_in_the_past(self):
        check_in = date.today() - timedelta(days=2)

        response = self._get_availability(
            checkIn=check_in.isoformat(),
            checkOut=(check_in + timedelta(days=4)).isoformat(),
        )

        self._assert_problem(response, 400, "check-in-in-the-past")

    def test_stay_too_long(self):
        response = self._get_availability(
            checkOut=(self.check_in + timedelta(days=31)).isoformat()
        )

        self._assert_problem(response, 400, "stay-too-long", maxNights=30)

    def test_check_in_too_far(self):
        check_in = date.today() + timedelta(days=800)

        response = self._get_availability(
            checkIn=check_in.isoformat(),
            checkOut=(check_in + timedelta(days=2)).isoformat(),
        )

        self._assert_problem(response, 400, "date-out-of-window", maxDaysAhead=730)

    def test_more_rooms_than_adults(self):
        response = self._get_availability(adults=1, rooms=2)

        self._assert_problem(
            response, 400, "occupancy-out-of-range", field="rooms", max=1
        )

    def test_too_many_children(self):
        response = self._get_availability(children=7)

        self._assert_problem(
            response, 400, "occupancy-out-of-range", field="children", max=6
        )

    def test_without_adults(self):
        response = self._get_availability(adults=0)

        self._assert_problem(
            response, 400, "occupancy-out-of-range", field="adults", min=1
        )
