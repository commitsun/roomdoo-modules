from odoo import api, fields, models

# The API gives each product a board service makes the guests consume a line
# id that says the product and the guests it is for: product id * 10 + code
BOARD_GUEST_CODES = {"adults": 1, "children": 2, "all": 3}


class ProductTemplate(models.Model):
    _inherit = "product.template"

    channel_available = fields.Boolean(
        string="Sale Channel Available",
        help="If checked, the product will be available for Channel",
        default=False,
    )

    def _get_billed_day_price(
        self,
        pricelist,
        consumption_date,
        pms_property_id,
        adults=0,
        children=0,
        partner_id=False,
        fiscal_position=False,
        company=None,
    ):
        """Total amount that the services of this board service will bill on a
        given consumption date for the given adults and children.

        Mirrors ``pms.service._get_price_unit_line``: pricelist price on the
        consumption date, then ``_fix_tax_included_price_company`` with the
        fiscal-position-mapped taxes. External-API callers use it to split a
        package price (room + board) into the room portion without diverging
        from the price the board service lines will persist.
        """
        self.ensure_one()
        company = company or self.env.user.company_id
        account_tax = self.env["account.tax"]
        guests = {"adults": adults, "children": children, "all": adults + children}
        total = 0.0
        board = self.with_context(pms_property_id=pms_property_id)
        for product, guest_type in board._get_board_service_products(adults, children):
            qty = guests[guest_type] if product.per_person else 1
            raw_price = pricelist._get_product_price(
                product=product.with_context(
                    property=pms_property_id,
                    consumption_date=consumption_date,
                ),
                quantity=qty,
                partner=partner_id,
                consumption_date=consumption_date,
                pms_property_id=pms_property_id,
                board_service_id=self.id,
                board_guest_type=guest_type,
                room_type_id=self.env.context.get("room_type_id"),
            )
            product_taxes = product.taxes_id.filtered(
                lambda r, c=company: not r.company_id or r.company_id == c,
            )
            line_taxes = (
                fiscal_position.map_tax(product_taxes)
                if fiscal_position
                else product_taxes
            )
            unit_price = account_tax._fix_tax_included_price_company(
                raw_price,
                product.taxes_id,
                line_taxes,
                company,
            )
            total += unit_price * qty
        return total

    @api.model
    def _api_board_line_id(self, product, guest_type):
        """The line id the API gives a product consumed with a board service
        by these guests."""
        return product.id * 10 + BOARD_GUEST_CODES[guest_type]

    @api.model
    def _api_board_line_guest_type(self, board_service_line_id, product_id):
        """:return: the guests a board service line id of the API is for, if
        it is the line of that product; else False."""
        if not board_service_line_id or board_service_line_id // 10 != product_id:
            return False
        code = board_service_line_id % 10
        return next(
            (guests for guests, value in BOARD_GUEST_CODES.items() if value == code),
            False,
        )

    def _get_api_board_lines(self, pms_property_id=False, room_type_id=False):
        """The lines of this board service in the API: the products a stay in
        the property (and room type) consumes with it, each one with the
        guests it is for.

        :return: list of (line id, product.product, guest type)
        """
        self.ensure_one()
        board = self.with_context(
            pms_property_id=pms_property_id or False,
            room_type_id=room_type_id or False,
        )
        return [
            (self._api_board_line_id(product, guest_type), product, guest_type)
            for product, guest_type in board._get_board_service_products(1, 1)
        ]
