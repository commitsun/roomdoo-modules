from odoo import models

from odoo.addons.extendable.registry import _extendable_registries_database


class ExtendableRegistryLoader(models.AbstractModel):
    _inherit = "extendable.registry.loader"

    def _register_hook(self):
        """Share one registry of extendable classes among all the databases.

        By default every database served by the process builds its own, which
        fails when one process serves several databases. Ours all run the same
        modules, so the first registry built serves every other one. Once
        built, the registry is not rebuilt until the process restarts.
        """
        if _extendable_registries_database:
            existing_registry = next(iter(_extendable_registries_database.values()))
            _extendable_registries_database[self.env.cr.dbname] = existing_registry
            return
        return super()._register_hook()
