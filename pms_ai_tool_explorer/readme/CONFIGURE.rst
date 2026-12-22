**Database user.** As a superuser of PostgreSQL, once per database server::

    CREATE ROLE ai_explorer_ro LOGIN PASSWORD '<password>'
        NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION
        CONNECTION LIMIT 4;
    ALTER ROLE ai_explorer_ro SET default_transaction_read_only = on;
    ALTER ROLE ai_explorer_ro SET statement_timeout = '30s';
    ALTER ROLE ai_explorer_ro SET idle_in_transaction_session_timeout = '60s';
    ALTER ROLE ai_explorer_ro SET lock_timeout = '5s';
    ALTER ROLE ai_explorer_ro SET work_mem = '64MB';
    ALTER ROLE ai_explorer_ro SET temp_file_limit = '2GB';

The functions of ``dblink`` (and of ``postgres_fdw``) can be run by anyone by
default: with them, the user could connect to another server. If no one else
needs them, revoke them from ``PUBLIC``.

Give the user and its password to the Odoo container, in the variables
``PMS_AI_EXPLORER_DB_USER`` (``ai_explorer_ro`` by default) and
``PMS_AI_EXPLORER_DB_PASSWORD``. The user must be able to connect from the
Odoo container (``pg_hba.conf``).

**Read permissions.** They are given at install, every day, and with
*AI > Explorer > Synchronise the read permissions*. *AI > Explorer > Hidden
from the explorer* lists what the user cannot read. Review the list before giving access to anyone.
To hide more, add tables (``pms_ai_tool_explorer.excluded_tables``) or
``table.column`` pairs (``pms_ai_tool_explorer.excluded_columns``), separated
by commas.

**Access.** Give the people the *AI explorer* group (*Read*, *Read and
write*, or *Administrator* to see the usage), add the tools to their MCP
server and, optionally, list them in *Allowed users* of each tool. The
changes need more: the people listed in *Allowed users* of ``explorer_write``
and ``explorer_undo``, *Write Enabled* on both tools, and the system
parameter ``pms_ai_tool.write_enabled``.

**System parameters**, all optional:

* ``pms_ai_tool_explorer.sql_enabled``: ``False`` switches the SQL off.
* ``pms_ai_tool_explorer.statement_timeout_ms``: time limit of a query (30000).
* ``pms_ai_tool_explorer.max_plan_cost``: highest cost estimated by
  PostgreSQL that a query may have (1e8). Calibrate it with real queries.
* ``pms_ai_tool_explorer.max_rows``: rows returned (500, at most 500).
* ``pms_ai_tool_explorer.max_export_rows``: rows of a CSV export (100000).
* ``pms_ai_tool_explorer.max_calls_per_hour``: calls per person and tool (200).
* ``pms_ai_tool_explorer.log_retention_days``: age of the purged calls (365).
* ``pms_ai_tool_explorer.export_retention_days``: age of the purged exports (7).
* ``pms_ai_tool_explorer.max_records``: records per change (50, at most 200).
* ``pms_ai_tool_explorer.write_denied_models``: prefixes of models that the
  changes must not touch, on top of the ones in the code.
* ``pms_ai_tool_explorer.write_extra_methods``: methods that the changes may
  call besides ``action_*`` and ``button_*``, as ``method`` or
  ``model.method``.
* ``pms_ai_tool_explorer.simulation_blocked_sequence_codes``: codes of the
  ``standard`` sequences that stop a simulation
  (``pms.checkin.partner,pos.config.simplified_invoice``).
