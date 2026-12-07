# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""Export the availability when the inventory per plan moves.

``pms.availability.plan.inventory`` (temporary, in ``pms``) holds the quota
and maximum availability per plan of the properties that still work per plan.
The availability the API clients get is capped by it, so a change in it has
to reach the export, as a change in ``pms.inventory.rule`` does.
"""

from odoo.addons.component.core import Component
from odoo.addons.component_event.components.event import skip_if

from .pms_availability.listener import buffer_property_exports_for_rooms

_RELEVANT_FIELDS = {
    "quota",
    "max_avail",
    "date",
    "room_type_id",
    "pms_property_id",
    "availability_plan_id",
}


class ChannelWubookPmsAvailabilityPlanInventoryListener(Component):
    _name = "channel.wubook.pms.availability.plan.inventory.listener"
    _inherit = "base.connector.listener"
    _apply_on = "pms.availability.plan.inventory"

    def _enqueue(self, record):
        if record.pms_property_id and record.room_type_id and record.date:
            buffer_property_exports_for_rooms(
                self.env,
                record.pms_property_id,
                record.room_type_id,
                record.date,
                record.date,
            )

    @skip_if(lambda self, record, **kwargs: self.no_connector_export(record))
    def on_record_create(self, record, fields=None):
        self._enqueue(record)

    @skip_if(lambda self, record, **kwargs: self.no_connector_export(record))
    def on_record_write(self, record, fields=None):
        if fields and not set(fields) & _RELEVANT_FIELDS:
            return
        self._enqueue(record)

    @skip_if(lambda self, record, **kwargs: self.no_connector_export(record))
    def on_record_unlink(self, record, fields=None):
        self._enqueue(record)
