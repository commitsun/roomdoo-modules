from odoo import SUPERUSER_ID, api


def post_init_hook(cr, registry):
    """Give the database user of the explorer its permissions, if it exists."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    env["pms.ai.explorer.grants"]._explorer_sync_grants()
