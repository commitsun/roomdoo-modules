# What an adopted portal user had before an access was noted down with the
# field names of 16: its groups as groups_id, which is group_ids in 19. A user
# in the middle of an access when the database is migrated would otherwise be
# given back without any group.
import json


def migrate(cr, version):
    cr.execute(
        "SELECT id, host_sso_portal_state FROM res_users "
        "WHERE host_sso_portal_state IS NOT NULL"
    )
    for user_id, raw in cr.fetchall():
        state = json.loads(raw)
        if "groups_id" not in state:
            continue
        state["group_ids"] = state.pop("groups_id")
        cr.execute(
            "UPDATE res_users SET host_sso_portal_state = %s WHERE id = %s",
            (json.dumps(state), user_id),
        )
