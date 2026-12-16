# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import psycopg2

from odoo.orm.model_classes import add_to_registry
from odoo.tools import mute_logger

from odoo.addons.component.core import Component
from odoo.addons.component.tests.common import TransactionComponentRegistryCase


class TestChannelBinding(TransactionComponentRegistryCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from .fake_models import FakeChannelBackend, FakeChannelBinding

        names = ["fake.channel.backend", "fake.channel.binding"]
        for model_cls in (FakeChannelBackend, FakeChannelBinding):
            add_to_registry(cls.registry, model_cls)
        cls.registry._setup_models__(cls.env.cr, names)
        cls.registry.init_models(cls.env.cr, names, {"models_to_check": True})
        for name in reversed(names):
            cls.addClassCleanup(cls.registry.__delitem__, name)
        cls._setup_registry(cls)
        cls.addClassCleanup(cls._teardown_registry, cls)
        cls.comp_registry.load_components("connector_pms")

        class FakeBinder(Component):
            _name = "fake.channel.binder"
            _inherit = "channel.binder"
            _collection = "fake.channel.backend"
            _apply_on = ["fake.channel.binding"]

        FakeBinder._build_component(cls.comp_registry)
        cls.backend = cls.env["fake.channel.backend"].create({"name": "B"})
        cls.partner = cls.env["res.partner"].create({"name": "P1"})
        cls.partner2 = cls.env["res.partner"].create({"name": "P2"})
        cls.Binding = cls.env["fake.channel.binding"]

    def _binding(self, partner, **vals):
        return self.Binding.create(
            dict(odoo_id=partner.id, backend_id=self.backend.id, **vals)
        )

    def test_bind_writes_external_id(self):
        binding = self._binding(self.partner)
        with self.backend.work_on("fake.channel.binding") as work:
            work.component(usage="binder").bind(42, binding)
        self.assertEqual(binding.external_id, 42)
        self.assertTrue(binding.sync_date)

    def test_same_external_id_twice_is_refused(self):
        self._binding(self.partner, external_id=7)
        with (
            self.assertRaises(psycopg2.IntegrityError),
            mute_logger("odoo.sql_db"),
            self.env.cr.savepoint(),
        ):
            self._binding(self.partner2, external_id=7)
            self.env.flush_all()

    def test_same_record_twice_is_refused(self):
        self._binding(self.partner, external_id=1)
        with (
            self.assertRaises(psycopg2.IntegrityError),
            mute_logger("odoo.sql_db"),
            self.env.cr.savepoint(),
        ):
            self._binding(self.partner, external_id=2)
            self.env.flush_all()

    def test_same_record_twice_allowed_when_not_exported(self):
        self._binding(self.partner, external_id=1)
        self._binding(self.partner, external_id=2, no_export=True)
        self.env.flush_all()
