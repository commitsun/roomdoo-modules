# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

"""``synced_export`` of a pricelist binding, in the database and in a form.

Adding a backend line in the connectors tab of a pricelist runs an onchange
where the lines already saved are NewId copies of their bindings: computing
their ``synced_export`` must not send those ids to the SQL query.
"""

from datetime import date

from odoo.tests import Form, tagged

from odoo.addons.component.tests.common import TransactionComponentCase
from odoo.addons.queue_job.tests.common import trap_jobs

from .test_listener_batching import _make_second_backend
from .test_master_sync import _make_backend_environment


@tagged("post_install", "-at_install")
class TestPricelistBindingSyncedExport(TransactionComponentCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _make_backend_environment(cls)
        _make_second_backend(cls)
        cls.env["channel.wubook.pms.room.type"].create(
            {
                "odoo_id": cls.room_type_a.id,
                "backend_id": cls.backend.id,
                "external_id": 111,
            }
        )
        cls.pricelist = cls.env["product.pricelist"].create(
            {"name": "PL synced export", "company_id": cls.company.id}
        )
        cls.binding = (
            cls.env["channel.wubook.product.pricelist"]
            .with_context(connector_no_export=True)
            .create(
                {
                    "odoo_id": cls.pricelist.id,
                    "backend_id": cls.backend.id,
                    "external_id": 7777,
                }
            )
        )

    def _mark_binding_synced(self):
        """Make the generic check pass, so the pricelist query is reached."""
        self.binding.with_context(connector_no_export=True).write(
            {"sync_date_export": self.binding.actual_write_date}
        )
        self.assertGreaterEqual(
            self.binding.sync_date_export, self.binding.actual_write_date
        )

    def test_synced_without_pending_items(self):
        self._mark_binding_synced()
        self.assertTrue(self.binding._is_synced_export())

    def test_not_synced_with_an_item_never_exported(self):
        with trap_jobs():
            self.env["product.pricelist.item"].create(
                {
                    "pricelist_id": self.pricelist.id,
                    "applied_on": "0_product_variant",
                    "compute_price": "fixed",
                    "product_id": self.product_a.id,
                    "fixed_price": 50.0,
                    "date_start_consumption": date.today(),
                    "date_end_consumption": date.today(),
                    "pms_property_ids": [(6, 0, [self.pms_property.id])],
                }
            )
            self.env.cr.precommit.run()
        self._mark_binding_synced()
        self.assertFalse(self.binding._is_synced_export())

    def test_form_adds_a_backend_next_to_a_synced_one(self):
        self._mark_binding_synced()
        self.assertTrue(self.binding.synced_export)
        form = Form(self.pricelist)
        with form.channel_wubook_bind_ids.new() as line:
            line.backend_id = self.backend_b
        with trap_jobs():
            form.save()
        self.assertEqual(
            self.pricelist.channel_wubook_bind_ids.backend_id,
            self.backend | self.backend_b,
        )
