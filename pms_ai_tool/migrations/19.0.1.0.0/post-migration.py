from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    cron = env.ref("pms_ai_tool.ir_cron_purge_mcp_server_log", raise_if_not_found=False)
    if cron:
        cron.unlink()
