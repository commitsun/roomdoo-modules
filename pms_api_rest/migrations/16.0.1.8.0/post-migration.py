"""The Spanish data of the API moves to pms_api_rest_l10n_es.

That module is auto-installable, but Odoo only auto-installs a module when one
of its dependencies is being installed. A database that already has the Spanish
localization would lose that data in the API until somebody installed the
module by hand, so it is scheduled here and Odoo installs it in this same
update.
"""

from openupgradelib import openupgrade


@openupgrade.migrate()
def migrate(env, version):
    modules = env["ir.module.module"]
    if not modules.search(
        [("name", "=", "pms_l10n_es"), ("state", "in", ("installed", "to upgrade"))]
    ):
        return
    bridge = modules.search(
        [("name", "=", "pms_api_rest_l10n_es"), ("state", "=", "uninstalled")]
    )
    bridge.button_install()
