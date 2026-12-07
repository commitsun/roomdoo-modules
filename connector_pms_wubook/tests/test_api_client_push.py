# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""What a Wubook export ships goes to the PMS API clients too.

Availability and restrictions are exported by window, so the window an export
ships is pushed to the API clients of the property (Neobookings) from the
exporters, as the per-night bindings did, and only when the export has
something to ship.
"""
from datetime import timedelta
from unittest import mock

from odoo.tests.common import tagged

from ..models.pms_api_client_push import _capture
from .test_availability_plan_ranges import RangeCase


@tagged("post_install", "-at_install")
class TestApiClientPushFromTheExport(RangeCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["pms.room"].create(
            {
                "name": "Push 1",
                "pms_property_id": cls.pms_property.id,
                "room_type_id": cls.room_type_a.id,
                "capacity": 2,
            }
        )
        cls.property_binding = cls.env[
            "channel.wubook.pms.property.availability"
        ].create(
            {
                "odoo_id": cls.pms_property.id,
                "backend_id": cls.backend.id,
                "external_id": cls.pms_property.id,
            }
        )
        cls.night = cls.today + timedelta(days=10)

    def _pending(self, binding, date_from, date_to):
        binding.with_context(connector_no_export=True).write(
            {"wubook_pending_date_from": date_from, "wubook_pending_date_to": date_to}
        )

    def _export(self, binding, skipped=False):
        """The steps of an export around the hooks: the capture ``_run`` does
        before exporting, and ``_after_export``.

        :return: the mock of the push to the API clients.
        """
        with self.backend.work_on(binding._name) as work:
            exporter = work.component(usage="direct.record.exporter")
        exporter.binding = binding
        with mock.patch.object(type(exporter), "_has_to_skip", return_value=skipped):
            _capture(exporter)
        with mock.patch.object(
            type(self.env["pms.property"]), "pms_api_push_window", create=True
        ) as push:
            exporter._after_export()
        return push

    def test_the_availability_window_exported_is_pushed(self):
        last = self.night + timedelta(days=2)
        self._pending(self.property_binding, self.night, last)
        push = self._export(self.property_binding)
        push.assert_called_once_with(
            "availability",
            self.night,
            last,
            room_type_ids=[self.room_type_a.id],
            retry=True,
        )
        # The export still resets its window
        self.assertFalse(self.property_binding.wubook_pending_date_from)

    def test_an_export_with_nothing_to_ship_pushes_nothing(self):
        self._pending(self.property_binding, self.night, self.night)
        push = self._export(self.property_binding, skipped=True)
        push.assert_not_called()

    def test_the_restrictions_window_exported_is_pushed_with_its_plan(self):
        last = self.night + timedelta(days=1)
        self._make_rule(self.night, last, min_stay=2)
        self._pending(self.plan_binding, self.night, last)
        push = self._export(self.plan_binding)
        push.assert_called_once_with(
            "restrictions",
            self.night,
            last,
            room_type_ids=[self.room_type_a.id],
            availability_plan_id=self.plan.id,
            retry=True,
        )
