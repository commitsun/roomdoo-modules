import datetime
from collections import defaultdict

from odoo import _, fields
from odoo.exceptions import MissingError, ValidationError

from odoo.addons.base_rest import restapi
from odoo.addons.base_rest_datamodel.restapi import Datamodel
from odoo.addons.component.core import Component
from odoo.addons.pms.models.pms_inventory_rule import (
    LEVEL_AGENCY,
    LEVEL_SALE_CHANNEL,
    NO_LIMIT,
)

from ..pms_api_rest_utils import pms_api_check_access, pms_api_check_internal_user

# Two years of nights per request: a planning or a batch change never needs more.
MAX_RANGE_DAYS = 731

UNLIMITED = (NO_LIMIT, NO_LIMIT)
ONE_DAY = datetime.timedelta(days=1)


class PmsChannelInventoryService(Component):
    """The inventory a property puts on sale through an agency or a sale
    channel, by night: what the planning shows and changes per channel.

    The general scope is left out on purpose: it keeps travelling on the plan
    rule payload of the calendar, which the front already reads and writes.
    """

    _inherit = "base.rest.service"
    _name = "pms.channel.inventory.service"
    _usage = "channel-inventory"
    _collection = "pms.services"

    @restapi.method(
        [(["/"], "GET")],
        input_param=Datamodel("pms.channel.inventory.search.param"),
        output_param=Datamodel("pms.channel.inventory.info", is_list=True),
        auth="jwt_api_pms",
    )
    def get_channel_inventory(self, search_param):
        pms_property = self._get_property(search_param.pmsPropertyId)
        date_from, date_to = self._get_dates(search_param.dateFrom, search_param.dateTo)
        Rule = self.env["pms.inventory.rule"].sudo()
        domain = [
            ("pms_property_id", "=", pms_property.id),
            ("date_from", "<=", date_to),
            ("date_to", ">=", date_from),
        ]
        # With no filter every scope is given; with one, only those asked for.
        filtered = bool(search_param.agencyIds or search_param.saleChannelIds)
        scopes = set()
        for rule in Rule.search(domain + [("agency_id", "!=", False)]):
            if not filtered or rule.agency_id.id in (search_param.agencyIds or []):
                scopes.add(("agency_id", rule.agency_id.id))
        for rule in Rule.search(domain + [("sale_channel_id", "!=", False)]):
            if not filtered or rule.sale_channel_id.id in (
                search_param.saleChannelIds or []
            ):
                scopes.add(("sale_channel_id", rule.sale_channel_id.id))
        Info = self.env.datamodels["pms.channel.inventory.info"]
        result = []
        free_rooms = self._get_free_rooms(pms_property, date_from, date_to)
        for field_name, scope_id in sorted(scopes):
            level = LEVEL_AGENCY if field_name == "agency_id" else LEVEL_SALE_CHANNEL
            winner = Rule._resolve_rules(
                pms_property.id, date_from, date_to, **{field_name: scope_id}
            )
            # What the scope can sell: its limits on top of the general ones,
            # with what it has sold taken from its quota.
            caps = Rule.get_inventory_caps(
                pms_property.id, date_from, date_to, **{field_name: scope_id}
            )
            for (rule_level, room_type_id, night), rule in sorted(winner.items()):
                if rule_level != level:
                    continue
                free = free_rooms.get((room_type_id, night), 0)
                cap = caps.get((room_type_id, night))
                result.append(
                    Info(
                        roomTypeId=room_type_id,
                        date=fields.Date.to_string(night),
                        agencyId=scope_id if field_name == "agency_id" else None,
                        saleChannelId=(
                            scope_id if field_name == "sale_channel_id" else None
                        ),
                        quota=rule.quota,
                        maxAvailability=rule.max_avail,
                        roomsOnSale=free if cap is None else min(free, cap),
                    )
                )
        return result

    def _get_free_rooms(self, pms_property, date_from, date_to):
        """Free rooms of every room type and night: the real availability
        of pms, or all the active rooms of the type where it has no record
        (nothing booked that night)."""
        rooms = (
            self.env["pms.room"]
            .sudo()
            .read_group(
                [("pms_property_id", "=", pms_property.id)],
                ["room_type_id"],
                ["room_type_id"],
            )
        )
        total = {
            group["room_type_id"][0]: group["room_type_id_count"] for group in rooms
        }
        free = {}
        night = date_from
        while night <= date_to:
            for room_type_id, count in total.items():
                free[(room_type_id, night)] = count
            night += datetime.timedelta(days=1)
        availability = (
            self.env["pms.availability"]
            .sudo()
            .search(
                [
                    ("pms_property_id", "=", pms_property.id),
                    ("date", ">=", date_from),
                    ("date", "<=", date_to),
                ]
            )
        )
        for record in availability:
            free[(record.room_type_id.id, record.date)] = max(record.real_avail, 0)
        return free

    @restapi.method(
        [(["/batch-changes"], "POST")],
        input_param=Datamodel("pms.channel.inventory.changes"),
        auth="jwt_api_pms",
    )
    def apply_channel_inventory_changes(self, changes_info):
        pms_api_check_internal_user(self.env.user)
        pms_property = self._get_property(changes_info.pmsPropertyId)
        for change in changes_info.changes:
            self._apply_change(pms_property, change)

    def _get_property(self, pms_property_id):
        pms_property = self.env["pms.property"].sudo().browse(pms_property_id)
        if not pms_property.exists():
            raise MissingError(_("Property not found"))
        pms_api_check_access(user=self.env.user, records=pms_property)
        return pms_property

    def _get_dates(self, date_from, date_to):
        date_from = fields.Date.to_date(date_from)
        date_to = fields.Date.to_date(date_to)
        if date_to < date_from:
            raise ValidationError(_("The last night cannot be before the first one."))
        if (date_to - date_from).days >= MAX_RANGE_DAYS:
            raise ValidationError(_("At most %s nights at once.") % MAX_RANGE_DAYS)
        return date_from, date_to

    def _apply_change(self, pms_property, change):
        if bool(change.agencyId) == bool(change.saleChannelId):
            raise ValidationError(
                _("A change applies to an agency or to a sale channel, not both.")
            )
        if change.quota is None and change.maxAvailability is None:
            raise ValidationError(_("A change has to set a quota or a maximum."))
        for value in (change.quota, change.maxAvailability):
            if value is not None and value < NO_LIMIT:
                raise ValidationError(
                    _("Use -1 for no limit and 0 to close; lower values mean nothing.")
                )
        weekdays = set(change.weekdays or [])
        if not weekdays <= set(range(1, 8)):
            raise ValidationError(_("Weekdays go from 1 (Monday) to 7 (Sunday)."))
        date_from, date_to = self._get_dates(change.dateFrom, change.dateTo)
        nights = [
            date_from + datetime.timedelta(days=offset)
            for offset in range((date_to - date_from).days + 1)
        ]
        nights = [
            night for night in nights if not weekdays or night.isoweekday() in weekdays
        ]
        # Only the agencies of a channel that takes inventory rules (Channex): a rule
        # for any other agency would only limit what it sells in the PMS itself.
        if change.agencyId and change.agencyId not in (
            pms_property._channel_inventory_agencies().ids
            if hasattr(pms_property, "_channel_inventory_agencies")
            else []
        ):
            raise ValidationError(
                _("This agency does not take inventory rules in this property.")
            )
        # Checked here: a rule for a channel that does not exist only fails when
        # written, as a foreign key error that tells the user nothing.
        if (
            change.saleChannelId
            and not self.env["pms.sale.channel"]
            .sudo()
            .browse(change.saleChannelId)
            .exists()
        ):
            raise MissingError(_("Sale channel not found"))
        room_types = (
            self.env["pms.room.type"]
            .sudo()
            .browse(set(change.roomTypeIds or []))
            .exists()
        )
        if (
            not room_types
            or len(room_types) != len(set(change.roomTypeIds))
            or room_types.filtered(
                lambda room_type: (
                    room_type.pms_property_ids
                    and pms_property not in room_type.pms_property_ids
                )
            )
        ):
            raise ValidationError(_("The room types have to be of the property."))
        if change.agencyId:
            scope = {"agency_id": change.agencyId}
        else:
            scope = {"sale_channel_id": change.saleChannelId}
        for room_type_id in room_types.ids:
            self._write_scope_nights(
                pms_property,
                room_type_id,
                scope,
                nights,
                change.quota,
                change.maxAvailability,
            )

    def _write_scope_nights(
        self, pms_property, room_type_id, scope, nights, quota, max_avail
    ):
        """Set the inventory of a scope on some nights, rewriting its rules.

        Stacking a new rule on top would also do it, since the rule written
        last wins, but a season opened and closed a few times would pile up
        rules nobody can read on the Odoo form. The rules of the scope around
        the nights are rewritten whole instead: the nights they cover outside
        the change keep what they said, and the nights left
        with no limit get no rule, which is what no limit means outside the
        general scope.
        """
        if not nights:
            return
        Rule = self.env["pms.inventory.rule"].sudo()
        level = LEVEL_AGENCY if "agency_id" in scope else LEVEL_SALE_CHANNEL
        targets = set(nights)
        touched = Rule.search(
            [
                ("pms_property_id", "=", pms_property.id),
                ("room_type_id", "=", room_type_id),
                ("agency_id", "=", scope.get("agency_id", False)),
                ("sale_channel_id", "=", scope.get("sale_channel_id", False)),
                # The rules right next to the nights too: a night closed beside
                # a closed range joins it instead of laying down a rule of its
                # own, which is what a planning saving night by night needs.
                ("date_from", "<=", max(targets) + ONE_DAY),
                ("date_to", ">=", min(targets) - ONE_DAY),
            ]
        )
        span_from = min([min(targets)] + touched.mapped("date_from"))
        span_to = max([max(targets)] + touched.mapped("date_to"))
        winner = Rule._resolve_rules(
            pms_property.id, span_from, span_to, room_type_ids=[room_type_id], **scope
        )
        wanted = {}
        changed = False
        for offset in range((span_to - span_from).days + 1):
            night = span_from + datetime.timedelta(days=offset)
            rule = winner.get((level, room_type_id, night))
            values = (rule.quota, rule.max_avail) if rule else UNLIMITED
            if night in targets:
                new_values = (
                    values[0] if quota is None else quota,
                    values[1] if max_avail is None else max_avail,
                )
                changed = changed or new_values != values
                values = new_values
            wanted[night] = values
        if not changed:
            return
        touched.unlink()
        nights_by_values = defaultdict(list)
        for night, values in wanted.items():
            if values != UNLIMITED:
                nights_by_values[values].append(night)
        for (rule_quota, rule_max_avail), value_nights in nights_by_values.items():
            for date_from, date_to in Rule.collapse_dates(value_nights):
                Rule.create(
                    {
                        "pms_property_id": pms_property.id,
                        "room_type_id": room_type_id,
                        "date_from": date_from,
                        "date_to": date_to,
                        "quota": rule_quota,
                        "max_avail": rule_max_avail,
                        **scope,
                    }
                )
