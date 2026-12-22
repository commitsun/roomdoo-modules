import logging
import os
import re
from collections import defaultdict

from psycopg2 import sql

from odoo import _, api, models
from odoo.exceptions import AccessError

_logger = logging.getLogger(__name__)

ROLE_ENV = "PMS_AI_EXPLORER_DB_USER"
PASSWORD_ENV = "PMS_AI_EXPLORER_DB_PASSWORD"
DEFAULT_ROLE = "ai_explorer_ro"
PARAM_EXCLUDED_TABLES = "pms_ai_tool_explorer.excluded_tables"
PARAM_EXCLUDED_COLUMNS = "pms_ai_tool_explorer.excluded_columns"
GROUP_ADMIN = "pms_ai_tool_explorer.group_explorer_admin"

# Tables hidden as a whole: settings, keys and logs of other tools.
EXCLUDED_TABLES = frozenset(
    {
        "ir_config_parameter",
        "ir_mail_server",
        "fetchmail_server",
        "payment_provider",
        "iap_account",
        "ir_act_server",
        "res_users_apikeys",
        "mcp_server",
        "mcp_server_key",
        "mcp_server_log",
        "pms_ai_confirmation",
        "pms_ai_explorer_log",
        "pms_ai_explorer_exclusion",
    }
)
SECRET_TABLE = re.compile(
    r"apikey|totp|oauth|passw|secret|credential|certificate", re.IGNORECASE
)
SECRET_COLUMN = re.compile(
    r"passw|^pass$|_pass$|token|secret|api_?key|apikey|pkey|private|signature"
    r"|totp|credential|hashed|salt|cert",
    re.IGNORECASE,
)
# Identity documents and bank accounts.
LISTED_COLUMNS = frozenset(
    {
        ("ir_attachment", "db_datas"),
        ("pms_checkin_partner", "document_number"),
        ("pms_checkin_partner", "support_number"),
        ("res_partner_id_number", "name"),
        ("res_partner_id_number", "support_number"),
        ("res_partner_bank", "acc_number"),
        ("res_partner_bank", "sanitized_acc_number"),
    }
)


class PmsAiExplorerGrants(models.AbstractModel):
    """Read permissions of the database user of the explorer.

    The SQL of the explorer runs as its own PostgreSQL user, never as the
    user of Odoo. That user may only read, column by column, the tables of
    the installed models, minus secrets, identity documents and bank
    accounts. Permissions are given per column: a view would depend on the
    tables of Odoo and could break or vanish in an upgrade.
    """

    _name = "pms.ai.explorer.grants"
    _description = "Read permissions of the database user of the AI explorer"

    @api.model
    def _explorer_role(self):
        return os.environ.get(ROLE_ENV) or DEFAULT_ROLE

    @api.model
    def _explorer_role_exists(self, role=None):
        self.env.cr.execute(
            "SELECT 1 FROM pg_roles WHERE rolname = %s", [role or self._explorer_role()]
        )
        return bool(self.env.cr.fetchone())

    @api.model
    def _explorer_extra_exclusions(self):
        """Tables and columns hidden by the system parameters, on top of the code."""
        params = self.env["ir.config_parameter"].sudo()
        tables = {
            name.strip()
            for name in (params.get_param(PARAM_EXCLUDED_TABLES) or "").split(",")
            if name.strip()
        }
        columns = set()
        for item in (params.get_param(PARAM_EXCLUDED_COLUMNS) or "").split(","):
            table, _dot, column = item.strip().partition(".")
            if table and column:
                columns.add((table, column))
        return tables, columns

    @api.model
    def _explorer_table_reason(self, table, extra_tables):
        if table in EXCLUDED_TABLES or SECRET_TABLE.search(table):
            return "table"
        if table in extra_tables:
            return "parameter"
        return None

    @api.model
    def _explorer_column_reason(self, table, column, extra_columns):
        if (table, column) in LISTED_COLUMNS:
            return "listed"
        if (table, column) in extra_columns:
            return "parameter"
        if SECRET_COLUMN.search(column):
            return "pattern"
        return None

    @api.model
    def _explorer_relations(self):
        """Tables and SQL views of the installed, non-transient models.

        Tables left behind by uninstalled modules are not readable: nobody
        knows what they mean any more.
        """
        names = set()
        for model in self.env.registry.models.values():
            if model._abstract or model._transient:
                continue
            names.add(model._table)
            for field in model._fields.values():
                if field.type == "many2many" and field.store and field.relation:
                    names.add(field.relation)
        self.env.cr.execute(
            """
            SELECT c.relname
              FROM pg_class c
              JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE n.nspname = 'public'
               AND c.relkind IN ('r', 'v', 'm', 'p')
               AND c.relname = ANY(%s)
            """,
            [sorted(names)],
        )
        return {row[0] for row in self.env.cr.fetchall()}

    @api.model
    def _explorer_plan(self):
        """What the user of the explorer must read, and what is hidden.

        :return: ``({table: [columns]}, [(table, column or False, reason)])``
        """
        extra_tables, extra_columns = self._explorer_extra_exclusions()
        self.env.cr.execute(
            """
            SELECT c.relname, a.attname
              FROM pg_attribute a
              JOIN pg_class c ON c.oid = a.attrelid
              JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE n.nspname = 'public'
               AND c.relname = ANY(%s)
               AND a.attnum > 0
               AND NOT a.attisdropped
             ORDER BY c.relname, a.attnum
            """,
            [sorted(self._explorer_relations())],
        )
        desired = defaultdict(list)
        exclusions = []
        hidden_tables = set()
        for table, column in self.env.cr.fetchall():
            table_reason = self._explorer_table_reason(table, extra_tables)
            if table_reason:
                if table not in hidden_tables:
                    hidden_tables.add(table)
                    exclusions.append((table, False, table_reason))
                continue
            column_reason = self._explorer_column_reason(table, column, extra_columns)
            if column_reason:
                exclusions.append((table, column, column_reason))
            else:
                desired[table].append(column)
        return desired, exclusions

    @api.model
    def _explorer_granted_columns(self, role):
        """Columns granted explicitly to ``role``: ``{table: {columns}}``."""
        self.env.cr.execute(
            """
            SELECT table_name, column_name
              FROM information_schema.column_privileges
             WHERE grantee = %s
               AND table_schema = 'public'
               AND privilege_type = 'SELECT'
            """,
            [role],
        )
        granted = defaultdict(set)
        for table, column in self.env.cr.fetchall():
            granted[table].add(column)
        return granted

    @api.model
    def _explorer_readable_columns(self, table):
        """Columns of ``table`` that the user of the explorer can read."""
        return sorted(
            self._explorer_granted_columns(self._explorer_role()).get(table, ())
        )

    @api.model
    def _explorer_column_count(self, table):
        self.env.cr.execute(
            """
            SELECT count(*)
              FROM pg_attribute a
              JOIN pg_class c ON c.oid = a.attrelid
              JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE n.nspname = 'public' AND c.relname = %s
               AND a.attnum > 0 AND NOT a.attisdropped
            """,
            [table],
        )
        return self.env.cr.fetchone()[0]

    @api.model
    def _explorer_sync_grants(self):
        """Give the user of the explorer what it must read, and nothing else.

        Runs at install, every day and on demand. Fails closed: a table or
        column created by an update stays hidden until the next run.
        """
        role = self._explorer_role()
        if not self._explorer_role_exists(role):
            _logger.warning(
                "AI explorer: the database user %s does not exist; nothing granted",
                role,
            )
            return {"role": role, "role_exists": False}
        cr = self.env.cr
        role_sql = sql.Identifier(role)
        # A grant on a whole table would also give its hidden columns.
        cr.execute(
            """
            SELECT DISTINCT table_name
              FROM information_schema.table_privileges
             WHERE grantee = %s AND table_schema = 'public'
            """,
            [role],
        )
        whole_tables = [row[0] for row in cr.fetchall()]
        for table in whole_tables:
            cr.execute(
                sql.SQL("REVOKE ALL ON TABLE {} FROM {}").format(
                    sql.Identifier(table), role_sql
                )
            )
        desired, exclusions = self._explorer_plan()
        granted = self._explorer_granted_columns(role)
        added = removed = 0
        for table in sorted(set(desired) | set(granted)):
            wanted = set(desired.get(table, ()))
            current = granted.get(table, set())
            to_add = sorted(wanted - current)
            to_remove = sorted(current - wanted)
            if to_add:
                cr.execute(
                    sql.SQL("GRANT SELECT ({}) ON TABLE {} TO {}").format(
                        sql.SQL(", ").join(map(sql.Identifier, to_add)),
                        sql.Identifier(table),
                        role_sql,
                    )
                )
                added += len(to_add)
            if to_remove:
                cr.execute(
                    sql.SQL("REVOKE SELECT ({}) ON TABLE {} FROM {}").format(
                        sql.SQL(", ").join(map(sql.Identifier, to_remove)),
                        sql.Identifier(table),
                        role_sql,
                    )
                )
                removed += len(to_remove)
        report = self.env["pms.ai.explorer.exclusion"].sudo()
        report.search([]).unlink()
        report.create(
            [
                {"relation": table, "column": column, "reason": reason}
                for table, column, reason in exclusions
            ]
        )
        summary = {
            "role": role,
            "role_exists": True,
            "tables": len(desired),
            "columns": sum(len(columns) for columns in desired.values()),
            "granted": added,
            "revoked": removed,
            "whole_tables_revoked": len(whole_tables),
            "hidden": len(exclusions),
        }
        _logger.info("AI explorer: read permissions synchronised: %s", summary)
        return summary

    @api.model
    def _cron_sync_grants(self):
        self._explorer_sync_grants()

    @api.model
    def action_explorer_sync(self):
        """Button of the administrators: synchronise now."""
        if not self.env.user.has_group(GROUP_ADMIN):
            raise AccessError(
                _("Only the administrators of the AI explorer can do it.")
            )
        summary = self.sudo()._explorer_sync_grants()
        if not summary["role_exists"]:
            message = (
                _(
                    "The database user %s does not exist: create it first (see the "
                    "configuration of the module)."
                )
                % summary["role"]
            )
            kind = "warning"
        else:
            message = (
                _(
                    "%(columns)s columns of %(tables)s tables readable; %(hidden)s "
                    "tables or columns hidden."
                )
                % summary
            )
            kind = "success"
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "message": message,
                "type": kind,
                "next": {"type": "ir.actions.client", "tag": "reload"},
            },
        }
