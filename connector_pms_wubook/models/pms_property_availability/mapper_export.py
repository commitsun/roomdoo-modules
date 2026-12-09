# Copyright 2021 Eric Antones <eantones@nuobit.com>
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import datetime

from odoo.addons.component.core import Component
from odoo.addons.connector.components.mapper import mapping
from odoo.addons.pms.models.pms_inventory_rule import LEVEL_GENERAL

# TEMPORARY model of ``pms``: the inventory per availability plan of the
# properties that still work per plan.
PLAN_INVENTORY_MODEL = "pms.availability.plan.inventory"


class ChannelWubookPmsPropertyAvailabilityMapperExport(Component):
    _name = "channel.wubook.pms.property.availability.mapper.export"
    _inherit = "channel.wubook.mapper.export"

    _apply_on = "channel.wubook.pms.property.availability"

    def _get_parity_availability_plan(self, backend):
        """:return: the availability plan of the backend's parity pricelist,
        or an empty recordset when it cannot be resolved."""
        if not backend.pricelist_external_id:
            return self.env["pms.availability.plan"]
        parity_binding = self.env["channel.wubook.product.pricelist"].search(
            [
                ("backend_id", "=", backend.id),
                ("external_id", "=", backend.pricelist_external_id),
            ],
            limit=1,
        )
        return parity_binding.odoo_id.availability_plan_id

    def _get_parity_plan_caps(self, backend, date_from, date_to, room_type_ids):
        """The inventory per plan of a property that still works per plan.

        TEMPORARY, as ``pms.availability.plan.inventory``. The migration
        removed the general inventory rules of such a property so that its
        plans are not capped twice, which leaves only the room type defaults
        at the general scope, ``0`` for most room types: every night exported
        went out closed. Wubook gets ONE number per room type and night, and
        before the inventory moved to ``pms.inventory.rule`` it was the one of
        the plan of the backend's parity pricelist. The other plans never
        reached Wubook.

        :return: ``{(room_type_id, date): int or None}`` with the nights the
            parity plan has a row for, ``None`` meaning no limit. Empty for a
            property on the new model or a parity plan that cannot be
            resolved, so the general scope decides as for any other property.
        """
        if PLAN_INVENTORY_MODEL not in self.env:
            return {}
        plan = self._get_parity_availability_plan(backend)
        if not plan:
            return {}
        return self.env[PLAN_INVENTORY_MODEL]._get_caps(
            plan.id,
            backend.pms_property_id.id,
            date_from,
            date_to,
            room_type_ids=room_type_ids,
        )

    @mapping
    def availabilities(self, record):
        """How many rooms of each type are on sale, night by night.

        The number is resolved here rather than read off a record: it is the
        physical availability of the night capped by the inventory declared
        for it, and neither of those is stored per night any more. A night
        nothing has touched has no ``pms.availability`` row at all, and it
        still has rooms to sell, which is exactly what the resolver falls
        back to.

        A property that still works per plan is capped, on the nights its
        parity plan has a row for, by that row (see
        ``_get_parity_plan_caps``); any other night is resolved as for any
        other property.

        A cap of ``None`` means no limit, and it comes from two places that
        must not be told the same thing. When a rule of the general scope
        wins the night, the rule itself declares no limit and every free room
        is on sale, as a rule with no limit did before the inventory moved to
        ``pms.inventory.rule``. Only when no rule covers the night, and the
        room type defaults set no limit either, is nothing declared at all,
        and then the default the connector holds for the room type is the
        ceiling.
        """
        window = record._wubook_export_window()
        if not window:
            return None
        date_from, date_to = window
        room_type_bindings = record._wubook_export_room_types()
        if not room_type_bindings:
            return None
        room_type_ids = room_type_bindings.mapped("odoo_id").ids
        pms_property_id = record.backend_id.pms_property_id.id
        real_avail = self.env["pms.availability"].get_real_avail_map(
            pms_property_id, date_from, date_to, room_type_ids=room_type_ids
        )
        # The property as a whole, not a channel of its own: what Wubook
        # sells is the inventory declared at the general scope.
        inventory_rules = self.env["pms.inventory.rule"]
        caps = inventory_rules.get_inventory_caps(
            pms_property_id, date_from, date_to, room_type_ids=room_type_ids
        )
        # Which nights a general rule wins, to tell "the rule sets no limit"
        # from "nothing is declared" (see the docstring).
        declared = {
            (room_type_id, date)
            for level, room_type_id, date in inventory_rules._resolve_rules(
                pms_property_id, date_from, date_to, room_type_ids=room_type_ids
            )
            if level == LEVEL_GENERAL
        }
        plan_caps = self._get_parity_plan_caps(
            record.backend_id, date_from, date_to, room_type_ids
        )
        items = []
        for offset in range((date_to - date_from).days + 1):
            date = date_from + datetime.timedelta(days=offset)
            for binding in room_type_bindings:
                key = (binding.odoo_id.id, date)
                if key in plan_caps:
                    # The row of the parity plan decides, as the rule of that
                    # plan did: a row with no limit sells every free room.
                    cap = plan_caps[key]
                else:
                    cap = caps.get(key)
                    if cap is None and key not in declared:
                        # Nothing declared for this night: the ceiling is the
                        # availability the connector defaults to for the type.
                        # A general rule with no limit is not this case: it
                        # sells every free room.
                        cap = binding.default_availability
                avail = real_avail[key]
                if cap is not None:
                    avail = min(avail, cap)
                items.append(
                    {
                        "date": date,
                        "id_room": binding.external_id,
                        "avail": avail,
                    }
                )
        return {"availabilities": items}
