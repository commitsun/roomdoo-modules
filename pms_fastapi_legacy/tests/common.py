# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo.addons.extendable.tests.common import ExtendableMixin


class LegacySchemasMixin(ExtendableMixin):
    """The schemas the services read and answer are extendable classes, which
    Odoo builds for each request: a test calling the services directly has to
    build them itself."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.init_extendable_registry()
        cls.addClassCleanup(cls.reset_extendable_registry)
