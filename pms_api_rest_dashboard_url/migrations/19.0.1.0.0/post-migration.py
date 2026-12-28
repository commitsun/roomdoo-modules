from odoo import SUPERUSER_ID, api

# The reports link took the user to the production dashboard with an old style
# URL; the 19.0 web client opens the dashboards from it but no longer reads
# which one was asked for. The record is noupdate, so the databases that still
# hold the old link get the new one here, whichever module created it.
OLD_REDIRECT = (
    "'/web#action=' + str(env.ref("
    "'spreadsheet_dashboard.ir_actions_dashboard_action').id)"
    " + '&dashboard_id=' + str(env.ref("
    "'spreadsheet_dasbhoard_pms.spreadsheet_dashboard_production').id)"
)
NEW_REDIRECT = (
    "'/odoo/dashboards?dashboard_id=' + str(env.ref("
    "'spreadsheet_dasbhoard_pms.spreadsheet_dashboard_production').id)"
)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    env["roomdoo.app.menu.url.param"].search(
        [("name", "=", "redirect_url"), ("value", "=", OLD_REDIRECT)]
    ).write({"value": NEW_REDIRECT})
