"""The full profile gets the job queue manager group.

The profiles are loaded with noupdate, so the group added to the data file does
not reach a database that already has the profile.
"""

from openupgradelib import openupgrade


@openupgrade.migrate()
def migrate(env, version):
    profile = env.ref("roomdoo_host_sso.profile_full", raise_if_not_found=False)
    group = env.ref("queue_job.group_queue_job_manager", raise_if_not_found=False)
    if profile and group:
        profile.write({"group_ids": [(4, group.id)]})
