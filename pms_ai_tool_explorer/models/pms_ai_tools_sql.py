import csv
import io
import logging
import os
import re

import psycopg2
from psycopg2 import errors as pg_errors

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import config

from odoo.addons.pms_ai_tool.tools import guarded_tool

from ..explorer import (
    SqlCheckError,
    check_select,
    plan_summary,
    sql_fingerprint,
    to_csv_value,
    to_json_value,
    truncate_text,
)
from .pms_ai_explorer_grants import PASSWORD_ENV
from .pms_ai_explorer_log import EXPORT_MARKER
from .pms_ai_tools_explorer import GROUP_READ, PURPOSE_SCHEMA

_logger = logging.getLogger(__name__)

PARAM_SQL_ENABLED = "pms_ai_tool_explorer.sql_enabled"
PARAM_SQL_TIMEOUT = "pms_ai_tool_explorer.statement_timeout_ms"
PARAM_MAX_PLAN_COST = "pms_ai_tool_explorer.max_plan_cost"
PARAM_MAX_ROWS = "pms_ai_tool_explorer.max_rows"
PARAM_MAX_EXPORT_ROWS = "pms_ai_tool_explorer.max_export_rows"
DEFAULT_SQL_TIMEOUT = 30000
DEFAULT_MAX_PLAN_COST = 1e8
DEFAULT_MAX_ROWS = 500
HARD_MAX_ROWS = 500
DEFAULT_MAX_EXPORT_ROWS = 100_000
MAX_CELL_CHARS = 500
PREVIEW_ROWS = 20
FETCH_CHUNK = 2000
MAX_LISTED_COLUMNS = 80
# Advisory locks of the explorer are (LOCK_NAMESPACE, uid): one query at a
# time per person.
LOCK_NAMESPACE = 41571
DENIED = re.compile(
    r"permission denied for (?:table|view|materialized view|relation) \"?([\w.]+)"
)


class PmsAiTools(models.AbstractModel):
    _inherit = "pms.ai.tools"

    @api.model
    def _explorer_param(self, name, default):
        value = self.env["ir.config_parameter"].sudo().get_param(name)
        return type(default)(value) if value not in (None, False, "") else default

    @api.model
    def _explorer_sql_check_message(self, error):
        messages = {
            "empty": _("The query is empty."),
            "several": _(
                "Only one statement is accepted: remove the semicolons in the middle."
            ),
            "not_read": _(
                "Only queries that read are accepted: SELECT, WITH, VALUES or TABLE."
            ),
            "function": _("The function %s cannot be used from the explorer.")
            % (error.detail or ""),
            "unclosed_comment": _("The query has a comment that is not closed."),
            "unclosed_text": _("The query has a text in quotes that is not closed."),
            "unclosed_name": _(
                "The query has a name in double quotes that is not closed."
            ),
        }
        return messages.get(error.code, _("The query cannot be run."))

    @api.model
    def _explorer_connect(self):
        """A new connection as the database user of the explorer.

        Never the cursor of Odoo: its user owns every table and is a
        superuser in our deployments.
        """
        role = self.env["pms.ai.explorer.grants"]._explorer_role()
        password = os.environ.get(PASSWORD_ENV)
        if not password:
            raise UserError(
                _(
                    "The explorer has no database user yet: an administrator must "
                    "set it up (see the configuration of the module)."
                )
            )
        timeout = self._explorer_param(PARAM_SQL_TIMEOUT, DEFAULT_SQL_TIMEOUT)
        options = " ".join(
            f"-c {name}={value}"
            for name, value in (
                ("statement_timeout", timeout),
                ("default_transaction_read_only", "on"),
                ("search_path", "public"),
                ("lock_timeout", 5000),
                ("idle_in_transaction_session_timeout", 60000),
            )
        )
        try:
            connection = psycopg2.connect(
                dbname=self.env.cr.dbname,
                user=role,
                password=password,
                host=config.get("db_host") or None,
                port=config.get("db_port") or None,
                connect_timeout=5,
                application_name=truncate_text(
                    f"pms_ai_explorer/{self.env.user.login}", 63
                ),
                options=options,
            )
        except psycopg2.OperationalError as error:
            if "too many connections" in str(error):
                raise UserError(
                    _("Too many explorer queries are running: try again in a minute.")
                ) from None
            _logger.warning("AI explorer: cannot connect as %s: %s", role, error)
            raise UserError(
                _(
                    "The explorer cannot connect to the database: an administrator "
                    "must check its database user."
                )
            ) from None
        connection.set_session(readonly=True, autocommit=False)
        return connection

    @api.model
    def _explorer_lock(self):
        self.env.cr.execute(
            "SELECT pg_try_advisory_xact_lock(%s, %s)", [LOCK_NAMESPACE, self.env.uid]
        )
        if not self.env.cr.fetchone()[0]:
            raise UserError(
                _("You already have an explorer query running: wait for it to finish.")
            )

    @api.model
    def _explorer_sql_error(self, error):
        """A plain message for an error of PostgreSQL."""
        text = (getattr(error, "pgerror", None) or str(error)).strip()
        if isinstance(error, pg_errors.QueryCanceled):
            seconds = (
                self._explorer_param(PARAM_SQL_TIMEOUT, DEFAULT_SQL_TIMEOUT) // 1000
            )
            return UserError(
                _(
                    "The query took longer than %s seconds and was cancelled. Narrow "
                    "the dates or the hotels, or filter by indexed columns."
                )
                % seconds
            )
        if isinstance(error, pg_errors.InsufficientPrivilege):
            match = DENIED.search(text)
            if match:
                table = match.group(1).split(".")[-1]
                grants = self.env["pms.ai.explorer.grants"]
                readable = grants._explorer_readable_columns(table)
                if readable and len(readable) >= grants._explorer_column_count(table):
                    # Every column can be read: the query wanted something else.
                    return UserError(
                        _("The explorer only reads: the query tried to change data.")
                    )
                if readable:
                    listed = readable[:MAX_LISTED_COLUMNS]
                    return UserError(
                        _(
                            "Some columns of %(table)s are hidden (secrets, identity "
                            "documents or bank accounts): name the columns instead "
                            "of using *. Readable: %(columns)s."
                        )
                        % {
                            "table": table,
                            "columns": ", ".join(listed)
                            + (" …" if len(readable) > len(listed) else ""),
                        }
                    )
                return UserError(_("The explorer cannot read the table %s.") % table)
            return UserError(
                _("The explorer is not allowed to do that: %s") % text.splitlines()[0]
            )
        if isinstance(
            error, pg_errors.ReadOnlySqlTransaction | pg_errors.FeatureNotSupported
        ):
            return UserError(
                _("The explorer only reads: the query tried to change data.")
            )
        return UserError(
            _("PostgreSQL refused the query: %s") % " ".join(text.splitlines()[:3])
        )

    @api.model
    def _explorer_export(self, cursor, max_rows):
        """Write the rows of ``cursor`` to a CSV attachment of the user."""
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        rows = cursor.fetchmany(FETCH_CHUNK)
        columns = [column.name for column in cursor.description or []]
        writer.writerow(columns)
        preview = []
        written = 0
        truncated = False
        while rows and not truncated:
            for row in rows:
                if written >= max_rows:
                    truncated = True
                    break
                writer.writerow([to_csv_value(value) for value in row])
                if len(preview) < PREVIEW_ROWS:
                    preview.append(row)
                written += 1
            else:
                rows = cursor.fetchmany(FETCH_CHUNK)
        name = "explorer-%s.csv" % fields.Datetime.now().strftime("%Y%m%d-%H%M%S")
        # The read tools run in a read-only savepoint: the attachment is
        # created in a transaction of its own, as the user, so that only the
        # user and the administrators can read it.
        with self.env.registry.cursor() as cr:
            env = api.Environment(cr, self.env.uid, dict(self.env.context))
            attachment = env["ir.attachment"].create(
                {
                    "name": name,
                    "raw": buffer.getvalue().encode("utf-8-sig"),
                    "mimetype": "text/csv",
                    "description": EXPORT_MARKER,
                }
            )
            url = (
                f"{attachment.get_base_url()}/web/content/{attachment.id}?download=true"
            )
            attachment_id = attachment.id
        return {
            "columns": columns,
            "rows": preview,
            "row_count": written,
            "truncated": truncated,
            "attachment_id": attachment_id,
            "export_url": url,
        }

    @api.model
    def _explorer_execute(self, statement, max_rows, count, export):
        connection = self._explorer_connect()
        try:
            with connection.cursor() as cursor:
                cursor.execute("EXPLAIN (FORMAT JSON) " + statement)
                cost, relations = plan_summary(cursor.fetchone()[0])
                max_cost = self._explorer_param(
                    PARAM_MAX_PLAN_COST, DEFAULT_MAX_PLAN_COST
                )
                if cost > max_cost:
                    raise UserError(
                        _(
                            "PostgreSQL estimates that the query is too heavy (cost "
                            "%(cost)s, limit %(limit)s). Filter by dates, hotels or "
                            "indexed columns, or aggregate before joining."
                        )
                        % {"cost": int(cost), "limit": int(max_cost)}
                    )
                total = None
                if count:
                    cursor.execute(
                        f"SELECT count(*) FROM ({statement}\n) AS explorer_count"
                    )
                    total = cursor.fetchone()[0]
            # A server-side cursor: PostgreSQL only accepts a SELECT or a VALUES
            # in DECLARE, and the rows are fetched in chunks. It is not closed
            # here: after an error that would fail and hide the error, and
            # closing the connection drops it anyway.
            cursor = connection.cursor(name="pms_ai_explorer")
            cursor.itersize = FETCH_CHUNK
            cursor.execute(statement)
            if export:
                max_export = self._explorer_param(
                    PARAM_MAX_EXPORT_ROWS, DEFAULT_MAX_EXPORT_ROWS
                )
                outcome = self._explorer_export(cursor, max_export)
            else:
                rows = cursor.fetchmany(max_rows + 1)
                outcome = {
                    "columns": [column.name for column in cursor.description or []],
                    "rows": rows[:max_rows],
                    "row_count": min(len(rows), max_rows),
                    "truncated": len(rows) > max_rows,
                }
        except psycopg2.Error as error:
            raise self._explorer_sql_error(error) from None
        finally:
            try:
                connection.rollback()
            except psycopg2.Error:
                pass
            connection.close()
        outcome.update(plan_cost=cost, relations=sorted(relations), total=total)
        return outcome

    @guarded_tool(
        input_schema={
            "query": {
                "type": "string",
                "maxLength": 20000,
                "description": "One PostgreSQL statement that reads: SELECT, WITH, "
                "VALUES or TABLE. Use explorer_schema first to find the tables "
                "and columns.",
            },
            "purpose": PURPOSE_SCHEMA,
            "max_rows": {
                "type": "integer",
                "minimum": 1,
                "maximum": HARD_MAX_ROWS,
                "description": f"Rows to return, {HARD_MAX_ROWS} at most.",
            },
            "count": {
                "type": "boolean",
                "description": "Also count all the rows of the query (it runs "
                "it twice).",
            },
            "export": {
                "type": "string",
                "enum": ["none", "csv"],
                "description": "csv writes up to 100,000 rows to a file that only "
                "the person can download, and returns its link and the first rows.",
            },
        },
        output_schema={
            "columns": {"type": "array", "items": {"type": "string"}},
            "rows": {"type": "array", "items": {"type": "array"}},
            "row_count": {"type": "integer"},
            "truncated": {"type": "boolean"},
            "total": {"type": "integer"},
            "relations": {"type": "array", "items": {"type": "string"}},
            "plan_cost": {"type": "number"},
            "export_url": {"type": "string"},
        },
        required_inputs=["query", "purpose"],
        log_result=False,
    )
    def _ai_explorer_sql(
        self, query, purpose, max_rows=None, count=False, export="none"
    ):
        with self._explorer_logged("sql", "select", purpose, query) as log:
            self._explorer_check_group(GROUP_READ)
            if self._explorer_param(PARAM_SQL_ENABLED, "True") not in (
                "1",
                "True",
                "true",
            ):
                raise UserError(_("The SQL of the explorer is switched off."))
            self._explorer_check_rate("sql")
            try:
                statement = check_select(query)
            except SqlCheckError as error:
                raise UserError(self._explorer_sql_check_message(error)) from None
            log["fingerprint"] = sql_fingerprint(statement)[0]
            self._explorer_lock()
            limit = min(
                max_rows or self._explorer_param(PARAM_MAX_ROWS, DEFAULT_MAX_ROWS),
                HARD_MAX_ROWS,
            )
            outcome = self._explorer_execute(statement, limit, count, export == "csv")
            log.update(
                row_count=outcome["row_count"],
                truncated=outcome["truncated"],
                plan_cost=outcome["plan_cost"],
                relations=", ".join(outcome["relations"]),
                attachment_id=outcome.get("attachment_id") or False,
            )
            return self._explorer_sql_answer(outcome, limit)

    @api.model
    def _explorer_sql_answer(self, outcome, limit):
        rows = [
            [to_json_value(value, MAX_CELL_CHARS) for value in row]
            for row in outcome["rows"]
        ]
        warnings = []
        if outcome.get("export_url"):
            summary = _(
                "%(count)s rows exported to CSV; the first %(shown)s are shown."
            ) % {
                "count": outcome["row_count"],
                "shown": len(rows),
            }
            if outcome["truncated"]:
                warnings.append(
                    _("The export stopped at %s rows: narrow the query.")
                    % outcome["row_count"]
                )
        else:
            summary = _("%s rows.") % outcome["row_count"]
            if outcome["truncated"]:
                warnings.append(
                    _(
                        "Only the first %s rows are shown: filter, aggregate or "
                        "export to CSV."
                    )
                    % limit
                )
        tz = self.env.user.tz or "Europe/Madrid"
        result = {
            "columns": outcome["columns"],
            "rows": rows,
            "row_count": outcome["row_count"],
            "truncated": outcome["truncated"],
            "relations": outcome["relations"],
            "plan_cost": outcome["plan_cost"],
        }
        if outcome["total"] is not None:
            result["total"] = outcome["total"]
        if outcome.get("export_url"):
            result["export_url"] = outcome["export_url"]
        return {
            "summary": summary,
            "definitions": [
                _(
                    "Datetime columns are in UTC, without time zone: use col AT TIME "
                    "ZONE 'UTC' AT TIME ZONE '%s' to see them in local time. Date "
                    "columns are already local."
                )
                % tz,
                _("Translatable fields are jsonb by language: name->>'es_ES'."),
                _(
                    "The query reads the whole database without the record rules of "
                    "Odoo: it sees every hotel and company."
                ),
            ],
            "warnings": warnings,
            "result": result,
        }
