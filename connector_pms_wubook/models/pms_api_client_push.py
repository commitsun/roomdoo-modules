# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""Push to the API clients (Neobookings) what the Wubook export ships.

The API clients of a property used to receive availability and restrictions
along with the per-night bindings the Wubook export mapped
(``connector_pms`` ``get_all_items``). Availability and restrictions are now
exported by window, with no per-night binding, so the window an export ships
is pushed to the API clients from the exporters themselves.
"""

from odoo.addons.component.core import Component


def _pushed_window(binding):
    """:return: ``(window, room_type_ids)`` the export of ``binding`` ships.

    Read before ``_after_export`` resets the pending window.
    """
    window = binding._wubook_export_window()
    if not window:
        return None, []
    room_types = binding._wubook_export_room_types()
    if room_types and room_types._name.startswith("channel.wubook."):
        room_types = room_types.mapped("odoo_id")
    return window, room_types.ids


def _can_push(pms_property):
    return bool(pms_property) and hasattr(pms_property, "pms_api_push_window")


def _capture(exporter):
    """Capture the window the export is about to ship.

    ``_after_export`` runs even when the export had nothing to do, and then the
    window is the whole accepted one: capturing it only when the export is not
    skipped keeps an idle export from pushing a year to the clients.
    """
    exporter._api_client_window = None
    if exporter.binding and not exporter._has_to_skip():
        exporter._api_client_window = _pushed_window(exporter.binding)


def _captured(exporter):
    """:return: ``(pms_property, window, room_type_ids)`` to push, or ``None``."""
    captured = getattr(exporter, "_api_client_window", None)
    if not captured:
        return None
    window, room_type_ids = captured
    pms_property = exporter.backend_record.pms_property_id
    if not (window and room_type_ids and _can_push(pms_property)):
        return None
    return pms_property, window, room_type_ids


class ChannelWubookPmsPropertyAvailabilityApiClientExporter(Component):
    _inherit = "channel.wubook.pms.property.availability.exporter"

    def _run(self, *args, **kwargs):
        _capture(self)
        return super()._run(*args, **kwargs)

    def _after_export(self):
        push = _captured(self)
        res = super()._after_export()
        if push:
            pms_property, window, room_type_ids = push
            pms_property.pms_api_push_window(
                "availability",
                window[0],
                window[1],
                room_type_ids=room_type_ids,
                retry=True,
            )
        return res


class ChannelWubookPmsAvailabilityPlanApiClientExporter(Component):
    _inherit = "channel.wubook.pms.availability.plan.exporter"

    def _run(self, *args, **kwargs):
        _capture(self)
        return super()._run(*args, **kwargs)

    def _after_export(self):
        push = _captured(self)
        plan = self.binding.odoo_id if self.binding else None
        res = super()._after_export()
        if push and plan:
            pms_property, window, room_type_ids = push
            # Only the clients whose main plan is this one get it.
            pms_property.pms_api_push_window(
                "restrictions",
                window[0],
                window[1],
                room_type_ids=room_type_ids,
                availability_plan_id=plan.id,
                retry=True,
            )
        return res
