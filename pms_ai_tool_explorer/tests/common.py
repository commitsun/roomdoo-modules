import os
import secrets
from unittest.mock import patch

from psycopg2 import sql

from odoo import SUPERUSER_ID, api
from odoo.sql_db import db_connect
from odoo.tests.common import TransactionCase, get_db_name, new_test_user

from odoo.addons.pms_ai_tool.tools import PARAM_ENVIRONMENT

from ..models.pms_ai_explorer_grants import PASSWORD_ENV, ROLE_ENV
from ..models.pms_ai_explorer_log import EXPORT_MARKER


class ExplorerCase(TransactionCase):
    """Tests with a real database user for the explorer.

    The SQL of the explorer runs on a connection of its own, and its log and
    exports are written in transactions of their own: they only see committed
    data, and the test transaction (repeatable read) does not see what they
    commit later. The role, its permissions and the users are committed
    before the test transaction starts, and dropped after it ends.
    """

    @classmethod
    def setUpClass(cls):
        cls.role = "ai_explorer_test_" + secrets.token_hex(4)
        cls.role_password = secrets.token_urlsafe(18)
        environ = patch.dict(
            os.environ, {ROLE_ENV: cls.role, PASSWORD_ENV: cls.role_password}
        )
        environ.start()
        cls.addClassCleanup(environ.stop)
        # Registered first, so it runs last: after the test cursor is closed.
        cls.addClassCleanup(cls._drop_committed_fixtures)
        cls.user_ids = []
        with db_connect(get_db_name()).cursor() as cr:
            cr.execute(
                sql.SQL(
                    "CREATE ROLE {} LOGIN PASSWORD %s NOSUPERUSER NOINHERIT "
                    "CONNECTION LIMIT 4"
                ).format(sql.Identifier(cls.role)),
                [cls.role_password],
            )
            env = api.Environment(cr, SUPERUSER_ID, {})
            for login, groups in (
                ("reader", "base.group_user,pms_ai_tool_explorer.group_explorer_read"),
                ("admin", "base.group_user,pms_ai_tool_explorer.group_explorer_admin"),
                ("outsider", "base.group_user"),
                (
                    "writer",
                    "base.group_user,base.group_partner_manager,"
                    "pms_ai_tool_explorer.group_explorer_write",
                ),
            ):
                user = new_test_user(env, login=f"{cls.role}_{login}", groups=groups)
                cls.user_ids.append(user.id)
            env["pms.ai.explorer.grants"]._explorer_sync_grants()
        super().setUpClass()
        cls.reader, cls.admin, cls.outsider, cls.writer = cls.env["res.users"].browse(
            cls.user_ids
        )
        cls.env["ir.config_parameter"].sudo().set_param(PARAM_ENVIRONMENT, "test")
        cls.tools = {
            name: cls.env.ref(f"pms_ai_tool_explorer.ai_tool_explorer_{name}")
            for name in ("sql", "schema", "code", "usage", "write", "undo")
        }

    @classmethod
    def _drop_committed_fixtures(cls):
        with db_connect(get_db_name()).cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            if cls.user_ids:
                env["pms.ai.explorer.log"].search(
                    [("user_id", "in", cls.user_ids)]
                ).unlink()
                env["ir.attachment"].search(
                    [
                        ("create_uid", "in", cls.user_ids),
                        ("description", "=", EXPORT_MARKER),
                    ]
                ).unlink()
                env["res.users"].browse(cls.user_ids).write({"active": False})
            role = sql.Identifier(cls.role)
            cr.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [cls.role])
            if cr.fetchone():
                cr.execute(sql.SQL("DROP OWNED BY {}").format(role))
                cr.execute(sql.SQL("DROP ROLE {}").format(role))

    def _run(self, tool_name, user, **kwargs):
        return self.tools[tool_name].with_user(user)._execute_tool(**kwargs)

    def _committed_logs(self, user, tool=None):
        """Log lines of ``user``, read outside the test transaction."""
        with db_connect(get_db_name()).cursor() as cr:
            query = """
                SELECT tool, operation, purpose, payload, fingerprint, relations,
                       row_count, truncated, state, error, attachment_id
                  FROM pms_ai_explorer_log
                 WHERE user_id = %s
            """
            params = [user.id]
            if tool:
                query += " AND tool = %s"
                params.append(tool)
            cr.execute(query + " ORDER BY id DESC", params)
            return cr.dictfetchall()
