"""The technical user gets the job queue manager group.

The groups of TECHNICAL_GROUPS are only granted when the module is installed,
so a group added later has to reach the technical user that already exists
here. A missing user is not created, nor an archived one reactivated.
"""

from openupgradelib import openupgrade

from odoo.addons.roomdoo_host_link.models.host_link import TECHNICAL_LOGIN


@openupgrade.migrate()
def migrate(env, version):
    group = env.ref("queue_job.group_queue_job_manager", raise_if_not_found=False)
    user = (
        env["res.users"]
        .with_context(active_test=False)
        .search([("login", "=", TECHNICAL_LOGIN)], limit=1)
    )
    if group and user:
        user.write({"groups_id": [(4, group.id)]})
