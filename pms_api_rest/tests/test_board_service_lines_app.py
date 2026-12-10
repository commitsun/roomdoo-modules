# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""The app (booking engine, batch changes) builds the board services of a
reservation from the lines of its board service: one per product the board
service makes the guests consume, with the guests it is for, priced by the
prices endpoint. The server keeps the board services the app sends and adds
the ones it did not send, so a reservation never ends up without them.
"""
import datetime
from unittest import mock

from odoo.tests import tagged

from odoo.addons.base_rest.controllers.main import _PseudoCollection
from odoo.addons.component.core import WorkContext
from odoo.addons.pms.tests.common import TestPms


@tagged("post_install", "-at_install")
class TestBoardServiceLinesApp(TestPms):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(user=cls.env["res.users"].browse(1))
        cls.env.user.write(
            {
                "pms_api_client": False,
                "company_ids": [(4, cls.pms_property1.company_id.id)],
                "pms_property_ids": [(4, cls.pms_property1.id)],
            }
        )
        cls.room_type_class1.pms_property_ids = [(6, 0, [cls.pms_property1.id])]
        cls.room_type = cls.env["pms.room.type"].create(
            {
                "pms_property_ids": [(6, 0, [cls.pms_property1.id])],
                "name": "Double Board Lines Test",
                "default_code": "DBL_BL",
                "class_id": cls.room_type_class1.id,
                "list_price": 50,
            }
        )
        cls.env["pms.room"].create(
            {
                "pms_property_id": cls.pms_property1.id,
                "name": "Room 401",
                "room_type_id": cls.room_type.id,
                "capacity": 3,
            }
        )
        cls.board = cls._create_board_service(
            "Board BB",
            guests=("adult", "child"),
            default_code="BB_BL",
            list_price=8.0,
            per_person=True,
            pms_property_ids=[(6, 0, [cls.pms_property1.id])],
        )
        cls.pricelist1.board_service_ids = [(4, cls.board.id)]
        cls.adult_breakfast = cls._board_service_variant(cls.board, "adults")
        cls.child_breakfast = cls._board_service_variant(cls.board, "children")
        for product, price in ((cls.adult_breakfast, 5.5), (cls.child_breakfast, 3)):
            cls.env["product.pricelist.item"].create(
                {
                    "pricelist_id": cls.pricelist1.id,
                    "applied_on": "0_product_variant",
                    "product_id": product.id,
                    "compute_price": "fixed",
                    "fixed_price": price,
                }
            )
        cls.sale_channel = cls.env["pms.sale.channel"].create(
            {"name": "Door", "channel_type": "direct"}
        )
        cls.checkin = datetime.date.today() + datetime.timedelta(days=30)
        cls.checkout = cls.checkin + datetime.timedelta(days=2)
        Template = cls.env["product.template"]
        cls.adult_line = Template._api_board_line_id(cls.adult_breakfast, "adults")
        cls.child_line = Template._api_board_line_id(cls.child_breakfast, "children")

    def _service(self, usage):
        collection = _PseudoCollection("pms.services", self.env)
        work = WorkContext(
            model_name="rest.service.registration", collection=collection
        )
        return work.component(usage=usage)

    def _lines(self, board=None):
        search_param = self.env.datamodels["pms.search.param"]
        return self._service("board-services").get_board_service_lines(
            (board or self.board).id,
            search_param(pmsPropertyId=self.pms_property1.id),
        )

    def _create_folio(self, services=None):
        reservation_info = self.env.datamodels["pms.reservation.info"]
        folio_info = self.env.datamodels["pms.folio.info"]
        info = folio_info(
            pmsPropertyId=self.pms_property1.id,
            pricelistId=self.pricelist1.id,
            saleChannelId=self.sale_channel.id,
            partnerName="App Guest",
            reservations=[
                reservation_info(
                    roomTypeId=self.room_type.id,
                    checkin=self.checkin.strftime("%Y-%m-%d"),
                    checkout=self.checkout.strftime("%Y-%m-%d"),
                    adults=2,
                    children=1,
                    boardServiceId=self.board.id,
                    services=services or [],
                )
            ],
        )
        # The channel push after the creation is out of the scope of the test
        with mock.patch.object(type(self.env["pms.property"]), "pms_api_push_batch"):
            folio_id = self._service("folios").create_folio(info)
        return self.env["pms.folio"].browse(folio_id).reservation_ids

    def _board_services(self, reservation):
        return {
            (service.product_id, service.board_guest_type): sorted(
                set(service.service_line_ids.mapped("price_unit"))
            )
            for service in reservation.service_ids.filtered("is_board_service")
        }

    def test_the_lines_say_the_product_and_the_guests(self):
        lines = {line.id: line for line in self._lines()}
        self.assertEqual(set(lines), {self.adult_line, self.child_line})
        adults = lines[self.adult_line]
        self.assertEqual(adults.productId, self.adult_breakfast.id)
        self.assertTrue(adults.isAdults)
        self.assertFalse(adults.isChildren)
        children = lines[self.child_line]
        self.assertEqual(children.productId, self.child_breakfast.id)
        self.assertTrue(children.isChildren)
        self.assertFalse(children.isAdults)

    def test_a_line_id_says_its_guests(self):
        Template = self.env["product.template"]
        self.assertEqual(
            Template._api_board_line_guest_type(
                self.child_line, self.child_breakfast.id
            ),
            "children",
        )
        # A line id of another product says nothing
        self.assertFalse(
            Template._api_board_line_guest_type(
                self.child_line, self.adult_breakfast.id
            )
        )
        self.assertFalse(Template._api_board_line_guest_type(False, 1))

    def test_a_line_is_priced_as_its_service(self):
        search_param = self.env.datamodels["pms.price.search.param"]
        day = self.checkin.strftime("%Y-%m-%d")
        prices = self._service("prices").get_prices(
            search_param(
                pmsPropertyId=self.pms_property1.id,
                pricelistId=self.pricelist1.id,
                boardServiceId=self.board.id,
                boardServiceLineId=self.child_line,
                isChildren=True,
                dateFrom=day,
                dateTo=day,
            )
        )
        self.assertEqual([price.price for price in prices], [3.0])

    def test_the_server_adds_the_board_services_the_app_did_not_send(self):
        reservation = self._create_folio()
        self.assertEqual(
            self._board_services(reservation),
            {
                (self.adult_breakfast, "adults"): [5.5],
                (self.child_breakfast, "children"): [3.0],
            },
        )

    def test_the_board_services_the_app_sends_keep_their_price(self):
        service_info = self.env.datamodels["pms.service.info"]
        service_line_info = self.env.datamodels["pms.service.line.info"]
        nights = [
            self.checkin + datetime.timedelta(days=i)
            for i in range(1, (self.checkout - self.checkin).days + 1)
        ]
        reservation = self._create_folio(
            [
                service_info(
                    productId=self.adult_breakfast.id,
                    isBoardService=True,
                    boardServiceLineId=self.adult_line,
                    serviceLines=[
                        service_line_info(
                            date=night.strftime("%Y-%m-%d"),
                            priceUnit=4.0,
                            discount=0,
                            quantity=2,
                        )
                        for night in nights
                    ],
                )
            ]
        )
        # The one sent, with the price the app showed; the other, the server's
        self.assertEqual(
            self._board_services(reservation),
            {
                (self.adult_breakfast, "adults"): [4.0],
                (self.child_breakfast, "children"): [3.0],
            },
        )

    def test_the_lines_are_the_products_of_the_property(self):
        Template = self.env["product.template"]
        if "board_component_ids" not in Template._fields:
            self.skipTest("Board services without components per property")
        coffee, milk = self.env["product.product"].create(
            [
                {"name": "Coffee", "type": "service", "per_person": True},
                {"name": "Milk", "type": "service", "per_person": True},
            ]
        )
        board = Template.create(
            {
                "name": "Coffee board",
                "type": "service",
                "is_board_service": True,
                "board_component_ids": [
                    (0, 0, {"product_id": coffee.id, "board_guest_type": "all"}),
                    (
                        0,
                        0,
                        {
                            "product_id": coffee.id,
                            "board_guest_type": "adults",
                            "pms_property_id": self.pms_property1.id,
                        },
                    ),
                    (
                        0,
                        0,
                        {
                            "product_id": milk.id,
                            "board_guest_type": "children",
                            "pms_property_id": self.pms_property1.id,
                        },
                    ),
                ],
            }
        )
        self.assertEqual(
            {
                (line.productId, line.isAdults, line.isChildren)
                for line in self._lines(board)
            },
            {(coffee.id, True, False), (milk.id, False, True)},
        )
