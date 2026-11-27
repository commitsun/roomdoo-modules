import datetime

from odoo import _, fields
from odoo.exceptions import MissingError, ValidationError

from odoo.addons.base_rest import restapi
from odoo.addons.base_rest_datamodel.restapi import Datamodel
from odoo.addons.component.core import Component

from ..pms_api_rest_utils import pms_api_check_access, pms_api_check_internal_user

# How far ahead unlinking a room type checks it keeps a price of its own.
UNLINK_HORIZON_DAYS = 365


class PmsRoomTypeService(Component):
    _inherit = "base.rest.service"
    _name = "pms.room.type.service"
    _usage = "room-types"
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
        input_param=Datamodel("pms.room.type.search.param"),
        output_param=Datamodel("pms.room.type.info", is_list=True),
        auth="jwt_api_pms",
    )
    def get_room_types(self, room_type_search_param):
        room_type_all_properties = (
            self.env["pms.room.type"].sudo().search([("pms_property_ids", "=", False)])
        )
        if room_type_search_param.pmsPropertyIds:
            room_types = set()
            for index, prop in enumerate(room_type_search_param.pmsPropertyIds):
                room_types_with_query_property = (
                    self.env["pms.room.type"]
                    .sudo()
                    .search([("pms_property_ids", "=", prop)])
                )
                if index == 0:
                    room_types = set(room_types_with_query_property.ids)
                else:
                    room_types = room_types.intersection(
                        set(room_types_with_query_property.ids)
                    )
            room_types_total = list(
                set(list(room_types) + room_type_all_properties.ids)
            )
        else:
            room_types_total = list(room_type_all_properties.ids)
        domain = [
            ("id", "in", room_types_total),
        ]

        result_rooms = []
        PmsRoomTypeInfo = self.env.datamodels["pms.room.type.info"]
        room_types = self.env["pms.room.type"].sudo().search(domain)
        pms_api_check_access(user=self.env.user, records=room_types)
        for room in room_types:
            result_rooms.append(
                PmsRoomTypeInfo(
                    id=room.id,
                    name=room.name,
                    pmsPropertyIds=room.pms_property_ids.mapped("id"),
                    defaultCode=room.default_code,
                    price=round(room.list_price, 2),
                    minPrice=room.min_price,
                    classId=room.class_id,
                    defaultMaxAvail=room.default_max_avail,
                    defaultQuota=room.default_quota,
                    maxOccupancy=room.max_occupancy,
                    defaultOccupancy=room.default_occupancy,
                    **self._get_price_derivation_info(room),
                )
            )
        return result_rooms

    @restapi.method(
        [
            (
                [
                    "/restricted/<int:room_type_id>",
                ],
                "GET",
            )
        ],
        output_param=Datamodel("pms.room.type.info", is_list=False),
        auth="jwt_api_pms",
    )
    def get_restricted_room_type(self, room_type_id):
        room_type_record = self.env["pms.room.type"].sudo().browse(room_type_id)
        if room_type_record.exists():
            PmsRoomTypeInfo = self.env.datamodels["pms.room.type.info"]
            return PmsRoomTypeInfo(
                id=room_type_record.id,
                name=room_type_record.name,
                pmsPropertyIds=room_type_record.pms_property_ids.mapped("id"),
                defaultCode=room_type_record.default_code,
                price=round(room_type_record.list_price, 2),
                minPrice=room_type_record.min_price,
                classId=room_type_record.class_id,
                defaultMaxAvail=room_type_record.default_max_avail,
                defaultQuota=room_type_record.default_quota,
                maxOccupancy=room_type_record.max_occupancy,
                defaultOccupancy=room_type_record.default_occupancy,
                **self._get_price_derivation_info(room_type_record),
            )
        else:
            raise MissingError(_("Room Type Class not found"))

    @restapi.method(
        [
            (
                [
                    "/<int:room_type_id>/price-derivation",
                ],
                "PATCH",
            )
        ],
        input_param=Datamodel("pms.room.type.price.derivation.change"),
        output_param=Datamodel("pms.room.type.info", is_list=False),
        auth="jwt_api_pms",
    )
    def update_price_derivation(self, room_type_id, change):
        """Set how the room type takes its price from another one.

        Written as the user, not as superuser: changing it is configuration,
        for whoever pms lets write room types (its managers), and the checks
        are those of pms (no loops, at most ten levels, a percentage above
        -100 %, a rounding not below zero). The connectors publish the prices
        it moves. Unlinking is refused while the room type has nights with no
        price of its own: it would sell them at its list price.
        """
        pms_api_check_internal_user(self.env.user)
        room_type = self.env["pms.room.type"].browse(room_type_id).exists()
        if not room_type:
            raise MissingError(_("Room type not found"))
        pms_property = self.env["pms.property"].sudo().browse(change.pmsPropertyId)
        pms_api_check_access(user=self.env.user, records=pms_property)
        pms_api_check_access(user=self.env.user, records=room_type.sudo())
        if "price_base_room_type_id" not in room_type._fields:
            raise ValidationError(_("This pms does not derive room type prices."))
        base = self.env["pms.room.type"]
        if change.baseRoomTypeId:
            base = self.env["pms.room.type"].browse(change.baseRoomTypeId).exists()
            if not base:
                raise MissingError(_("Room type not found"))
            pms_api_check_access(user=self.env.user, records=base.sudo())
        derivation_type = change.type or room_type.price_derivation_type
        if derivation_type not in ("amount", "percent"):
            raise ValidationError(_("The variation is an amount or a percentage."))
        pricelists = self.env["product.pricelist"].browse(change.pricelistIds or [])
        if len(pricelists.exists()) != len(pricelists):
            raise MissingError(_("Pricelist not found"))
        if not base and room_type.sudo().price_base_room_type_id:
            self._check_own_prices_left(room_type.sudo(), pms_property)
        room_type.write(
            {
                "price_base_room_type_id": base.id or False,
                "price_derivation_type": derivation_type,
                "price_derivation_value": change.value or 0.0,
                "price_derivation_rounding": change.rounding or 0.0,
                "price_derivation_pricelist_ids": [(6, 0, pricelists.ids)],
            }
        )
        return self.get_restricted_room_type(room_type.id)

    def _check_own_prices_left(self, room_type, pms_property):
        """Refuse to unlink a room type that would be left without a price.

        In every pricelist of the property where it derives its price and that
        is priced by day (no formula of its own over the rooms), each night of
        the next year needs a price of the day of the room type: those without
        one would fall back on its list price.
        """
        today = fields.Date.context_today(room_type)
        last = today + datetime.timedelta(days=UNLINK_HORIZON_DAYS - 1)
        Item = self.env["product.pricelist.item"].sudo()
        pricelists = (
            self.env["product.pricelist"]
            .sudo()
            .search([("is_pms_available", "=", True)])
            .filtered(
                lambda pricelist: not pricelist.pms_property_ids
                or pms_property in pricelist.pms_property_ids
            )
        )
        for pricelist in pricelists:
            if not room_type._get_price_derivation(pricelist):
                continue
            formula = Item.search_count(
                [
                    ("pricelist_id", "=", pricelist.id),
                    ("compute_price", "=", "formula"),
                    ("applied_on", "in", ("3_global", "2_product_category")),
                ]
            )
            if formula:
                continue
            items = Item.search(
                [
                    ("pricelist_id", "=", pricelist.id),
                    ("applied_on", "=", "0_product_variant"),
                    ("product_id", "=", room_type.product_id.id),
                    ("pms_property_ids", "in", [pms_property.id]),
                    ("date_start_consumption", "<=", last),
                    ("date_end_consumption", ">=", today),
                ]
            )
            priced = set()
            for item in items:
                night = max(item.date_start_consumption, today)
                while night <= min(item.date_end_consumption, last):
                    priced.add(night)
                    night += datetime.timedelta(days=1)
            missing = UNLINK_HORIZON_DAYS - len(priced)
            if missing:
                raise ValidationError(
                    _(
                        "%(room_type)s has no price of its own on %(nights)s "
                        "nights of %(pricelist)s in the next year: unlinked, "
                        "it would sell them at its list price. Set its prices "
                        "first, or keep it derived.",
                        room_type=room_type.name,
                        nights=missing,
                        pricelist=pricelist.name,
                    )
                )

    def _get_price_derivation_info(self, room_type):
        """The room type the price is derived from, its variation and where.

        Values of the room type info. The variation (type and value) applies
        in the pricelists the price is derived in (all of them when the list
        is empty), on the days they have no rule of their own for the room
        type. They are all None when the price is not derived, and missing
        while the pms module installed does not derive room type prices yet.
        """
        if "price_base_room_type_id" not in room_type._fields:
            return {}
        # Read as stored, as pms does: neither the access of the user to the
        # pricelists nor archiving them may empty the list, which would read
        # as deriving the price in all the pricelists
        stored = room_type.sudo().with_context(active_test=False)
        if not stored.price_base_room_type_id:
            return {
                "priceBaseRoomTypeId": None,
                "priceDerivationType": None,
                "priceDerivationValue": None,
                "priceDerivationRounding": None,
                "priceDerivationPricelistIds": None,
            }
        return {
            "priceBaseRoomTypeId": stored.price_base_room_type_id.id,
            "priceDerivationType": stored.price_derivation_type,
            "priceDerivationValue": stored.price_derivation_value,
            "priceDerivationRounding": stored.price_derivation_rounding,
            "priceDerivationPricelistIds": sorted(
                stored.price_derivation_pricelist_ids.ids
            ),
        }
