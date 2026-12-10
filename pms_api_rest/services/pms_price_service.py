from datetime import datetime, timedelta

from odoo import _, fields
from odoo.exceptions import MissingError, ValidationError

from odoo.addons.base_rest import restapi
from odoo.addons.base_rest_datamodel.restapi import Datamodel
from odoo.addons.component.core import Component

from ..pms_api_rest_utils import pms_api_check_access


class PmsPriceService(Component):
    _inherit = "base.rest.service"
    _name = "pms.price.service"
    _usage = "prices"
    _collection = "pms.services"

    @restapi.method(
        [
            (
                [
                    "/",
                ],
                "GET",
            )
        ],
        input_param=Datamodel("pms.price.search.param"),
        output_param=Datamodel("pms.price.info", is_list=True),
        auth="jwt_api_pms",
    )
    def get_prices(self, prices_search_param):
        product = room_type = board_service = False
        if prices_search_param.roomTypeId:
            room_type = (
                self.env["pms.room.type"]
                .sudo()
                .search([("id", "=", prices_search_param.roomTypeId)])
            )
            pms_api_check_access(user=self.env.user, records=room_type)
        elif prices_search_param.productId:
            product = (
                self.env["product.product"]
                .sudo()
                .search([("id", "=", prices_search_param.productId)])
            )
            pms_api_check_access(user=self.env.user, records=product)
        elif (
            prices_search_param.boardServiceLineId
            and not prices_search_param.boardServiceId
        ):
            raise ValidationError(
                _("Mandatory board service id is missing for board service line")
            )
        elif prices_search_param.boardServiceId:
            if prices_search_param.isAdults and prices_search_param.isChildren:
                raise ValidationError(
                    _(
                        "It is not allowed to filter by adults and children simultaneously"  # noqa: E501
                    )
                )
            if (
                not prices_search_param.isAdults
                and not prices_search_param.isChildren
                and not prices_search_param.boardServiceLineId
            ):
                raise ValidationError(
                    _(
                        """
                    It is necessary to indicate whether
                    the board service is for adults or children.
                    """
                    )
                )
            board_service = (
                self.env["product.template"]
                .sudo()
                .search(
                    [
                        ("id", "=", prices_search_param.boardServiceId),
                        ("is_board_service", "=", True),
                    ]
                )
            )
            pms_api_check_access(user=self.env.user, records=board_service)
        else:
            raise MissingError(_("Wrong input param"))

        PmsPriceInfo = self.env.datamodels["pms.price.info"]
        result_prices = []
        # Only room types are priced by who stays in them
        adults = prices_search_param.adults if room_type else False
        children = prices_search_param.children if room_type else False
        date_from = fields.Date.from_string(prices_search_param.dateFrom)
        date_to = fields.Date.from_string(prices_search_param.dateTo)
        dates = [
            date_from + timedelta(days=x)
            for x in range(0, (date_to - date_from).days + 1)
        ]
        for price_date in dates:
            if board_service:
                result_prices.append(
                    PmsPriceInfo(
                        date=datetime.combine(
                            price_date, datetime.min.time()
                        ).isoformat(),
                        price=round(
                            self._get_board_service_price(
                                board_service=board_service,
                                board_type="adults"
                                if prices_search_param.isAdults
                                else "children",
                                pms_property_id=prices_search_param.pmsPropertyId,
                                pricelist_id=prices_search_param.pricelistId,
                                partner_id=prices_search_param.partnerId,
                                product_qty=prices_search_param.productQty,
                                consumption_date=price_date,
                                board_service_line_id=prices_search_param.boardServiceLineId
                                or False,
                            ),
                            2,
                        ),
                    )
                )
            else:
                result_prices.append(
                    PmsPriceInfo(
                        date=datetime.combine(
                            price_date, datetime.min.time()
                        ).isoformat(),
                        price=round(
                            self._get_product_price(
                                product=product if product else room_type.product_id,
                                pms_property_id=prices_search_param.pmsPropertyId,
                                pricelist_id=prices_search_param.pricelistId,
                                partner_id=prices_search_param.partnerId,
                                product_qty=prices_search_param.productQty,
                                consumption_date=price_date,
                                adults=adults,
                                children=children,
                            ),
                            2,
                        ),
                    )
                )
        return result_prices

    def _get_product_price(
        self,
        product,
        pms_property_id,
        pricelist_id=False,
        partner_id=False,
        product_qty=False,
        consumption_date=False,
        adults=False,
        children=False,
        **board_kwargs,
    ):
        pms_property = self.env["pms.property"].sudo().browse(pms_property_id)
        pms_api_check_access(user=self.env.user, records=pms_property)
        # Reservations without pricelist (e.g. invitations created without
        # choosing a rate) still need prices for their services: fall back to
        # the property default pricelist, as pms does for new reservations.
        pricelist = (
            self.env["product.pricelist"].sudo().browse(pricelist_id)
            if pricelist_id
            else pms_property.default_pricelist_id
        )
        product = product.with_context(
            property=pms_property_id,
            consumption_date=consumption_date,
        )
        if pricelist:
            # Priced the same way as the nights of a reservation: the adults
            # derive it from the default occupancy of the room type, and the
            # children are charged on top where a module adds their fee
            price = pricelist._get_product_price(
                product=product,
                quantity=product_qty or 1,
                consumption_date=consumption_date,
                pms_property_id=pms_property_id,
                occupancy=adults,
                children=children,
                pricelist=pricelist,
                **board_kwargs,
            )
        else:
            price = product.lst_price
        return self.env["account.tax"]._fix_tax_included_price_company(
            price,
            product.taxes_id,
            product.taxes_id,  # Not exist service line, we repeat product taxes
            pms_property.company_id,
        )

    def _get_board_service_price(
        self,
        board_service,
        board_type,
        pms_property_id,
        pricelist_id=False,
        partner_id=False,
        product_qty=False,
        consumption_date=False,
        board_service_line_id=False,
    ):
        """Price of a line of the board service (or of all its lines for these
        guests): the products it makes the guests of the property consume,
        priced as their services will be"""
        pms_property = self.env["pms.property"].sudo().browse(pms_property_id)
        pms_api_check_access(user=self.env.user, records=pms_property)
        lines = board_service._get_api_board_lines(pms_property_id)
        if board_service_line_id:
            lines = [line for line in lines if line[0] == board_service_line_id]
        else:
            lines = [line for line in lines if line[2] in (board_type, "all")]
        price = 0
        for _line_id, product, guest_type in lines:
            price += self._get_product_price(
                product=product,
                pms_property_id=pms_property_id,
                pricelist_id=pricelist_id,
                partner_id=partner_id,
                product_qty=product_qty or 1,
                consumption_date=consumption_date,
                board_service_id=board_service.id,
                board_guest_type=guest_type,
            )
        return price
