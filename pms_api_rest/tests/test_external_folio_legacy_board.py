# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""External integrations send the price of each night with the board service
included, and the board service price is deducted from it to get the room
price. A reservation kept from before board services were products has board
services without guest type, and its board services are left as they are
when it gets a board service: the price to deduct must be the one of the board
services it already has, not the one of the pricelist, or the folio comes out
short of the amount sent.
"""
import datetime

from odoo.tests import tagged

from odoo.addons.base_rest.controllers.main import _PseudoCollection
from odoo.addons.component.core import WorkContext
from odoo.addons.pms.tests.common import TestPms


@tagged("post_install", "-at_install")
class TestExternalFolioLegacyBoard(TestPms):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(user=cls.env["res.users"].browse(1))
        # Act as an external app: it is the path that deducts the board
        # service price from the night price
        cls.env.user.write(
            {
                "pms_api_client": True,
                "company_ids": [(4, cls.pms_property1.company_id.id)],
                "pms_property_ids": [(4, cls.pms_property1.id)],
            }
        )
        cls.room_type_class1.pms_property_ids = [(6, 0, [cls.pms_property1.id])]
        cls.room_type = cls.env["pms.room.type"].create(
            {
                "pms_property_ids": [(6, 0, [cls.pms_property1.id])],
                "name": "Double Legacy Board Test",
                "default_code": "DBL_LGB",
                "class_id": cls.room_type_class1.id,
                "list_price": 50,
            }
        )
        cls.env["pms.room"].create(
            {
                "pms_property_id": cls.pms_property1.id,
                "name": "Room 401",
                "room_type_id": cls.room_type.id,
                "capacity": 2,
            }
        )
        # Breakfast of 8 per person: 16 a night for 2 adults
        cls.board = cls._create_board_service(
            "Board BB",
            default_code="BB_LGB",
            list_price=8.0,
            per_person=True,
            pms_property_ids=[(6, 0, [cls.pms_property1.id])],
        )
        cls.pricelist1.board_service_ids = [(4, cls.board.id)]
        cls.sale_channel = cls.env["pms.sale.channel"].create(
            {"name": "Direct", "channel_type": "direct"}
        )
        cls.checkin = datetime.date.today() + datetime.timedelta(days=30)
        cls.checkout = cls.checkin + datetime.timedelta(days=2)

    def _folio_service(self):
        collection = _PseudoCollection("pms.services", self.env)
        work = WorkContext(
            model_name="rest.service.registration", collection=collection
        )
        return work.component(usage="folios")

    def _folio_info(self, price, state_code=None):
        reservation_line_info = self.env.datamodels["pms.reservation.line.info"]
        reservation_info = self.env.datamodels["pms.reservation.info"]
        folio_info = self.env.datamodels["pms.folio.info"]
        nights = [
            self.checkin + datetime.timedelta(days=i)
            for i in range((self.checkout - self.checkin).days)
        ]
        return folio_info(
            pmsPropertyId=self.pms_property1.id,
            pricelistId=self.pricelist1.id,
            saleChannelId=self.sale_channel.id,
            partnerName="External Guest",
            externalReference="EXT-LGB-1",
            reservations=[
                reservation_info(
                    roomTypeId=self.room_type.id,
                    checkin=self.checkin.strftime("%Y-%m-%d"),
                    checkout=self.checkout.strftime("%Y-%m-%d"),
                    adults=2,
                    children=0,
                    boardServiceId=self.board.id,
                    stateCode=state_code,
                    reservationLines=[
                        reservation_line_info(
                            date=night.strftime("%Y-%m-%d"),
                            price=price,
                            discount=0,
                        )
                        for night in nights
                    ],
                )
            ],
        )

    def _reservation_without_board(self, legacy):
        """A reservation with its breakfast already billed at 5 per person
        (10 a night) and no board service assigned. If ``legacy``, its board
        services have no guest type, as the ones kept from before board
        services were products."""
        service = self._folio_service()
        folio = self.env["pms.folio"].browse(
            service.create_folio(self._folio_info(price=70))
        )
        reservation = folio.reservation_ids
        board_services = reservation.service_ids.filtered("is_board_service")
        board_services.write(
            {
                "service_line_ids": [(5, 0, 0)]
                + [
                    (
                        0,
                        0,
                        {
                            "date": self.checkin + datetime.timedelta(days=day),
                            "day_qty": 2,
                            "price_unit": 5.0,
                        },
                    )
                    for day in (1, 2)
                ]
            }
        )
        self.assertEqual(sum(board_services.mapped("price_total")), 20.0)
        if legacy:
            board_services.write({"board_guest_type": False})
        reservation.with_context(skip_compute_board_service_ids=True).write(
            {"board_service_id": False}
        )
        return folio, reservation

    def test_legacy_board_services_price_deducted(self):
        # ARRANGE
        folio, reservation = self._reservation_without_board(legacy=True)
        # ACT: the integration sends the reservation again, with its board
        service = self._folio_service()
        service.update_folio_values(
            folio, self._folio_info(price=80, state_code=reservation.state)
        )
        # ASSERT
        self.assertEqual(reservation.board_service_id, self.board)
        self.assertEqual(
            reservation.reservation_line_ids.mapped("price"),
            # 80 minus the breakfast already billed: 5 per person, 2 adults
            [70.0, 70.0],
            "The nights must keep the payload price minus the board services "
            "the reservation already has",
        )

    def test_board_services_with_guest_type_pricelist_price_deducted(self):
        # ARRANGE
        folio, reservation = self._reservation_without_board(legacy=False)
        # ACT
        service = self._folio_service()
        service.update_folio_values(
            folio, self._folio_info(price=80, state_code=reservation.state)
        )
        # ASSERT: the board services are computed again from the board
        # service, so the price to deduct is the one of the pricelist
        self.assertEqual(
            reservation.reservation_line_ids.mapped("price"),
            # 80 minus a breakfast of 8 per person for 2 adults
            [64.0, 64.0],
            "The nights must keep the payload price minus the board service "
            "price of the pricelist",
        )
