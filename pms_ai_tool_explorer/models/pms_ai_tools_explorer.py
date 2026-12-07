import time
from contextlib import contextmanager
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

GROUP_READ = "pms_ai_tool_explorer.group_explorer_read"
GROUP_ADMIN = "pms_ai_tool_explorer.group_explorer_admin"
PARAM_MAX_CALLS_PER_HOUR = "pms_ai_tool_explorer.max_calls_per_hour"
DEFAULT_MAX_CALLS_PER_HOUR = 200

PURPOSE_SCHEMA = {
    "type": "string",
    "maxLength": 1000,
    "description": "The question of the person, word for word as they asked it. "
    "It is kept with the call: the team reads it to turn what is asked often "
    "into specific tools.",
}


class PmsAiTools(models.AbstractModel):
    _inherit = "pms.ai.tools"

    @api.model
    def _explorer_check_group(self, group):
        if not self.env.user.has_group(group):
            raise AccessError(
                _("The explorer tools are only for the team that has been given them.")
            )

    @api.model
    def _explorer_check_rate(self, tool):
        limit = int(
            self.env["ir.config_parameter"]
            .sudo()
            .get_param(PARAM_MAX_CALLS_PER_HOUR, DEFAULT_MAX_CALLS_PER_HOUR)
        )
        calls = (
            self.env["pms.ai.explorer.log"]
            .sudo()
            .search_count(
                [
                    ("user_id", "=", self.env.uid),
                    ("tool", "=", tool),
                    ("create_date", ">=", fields.Datetime.now() - timedelta(hours=1)),
                ]
            )
        )
        if calls >= limit:
            raise UserError(
                _(
                    "You reached the limit of %s calls per hour to this tool: try "
                    "again later."
                )
                % limit
            )

    @contextmanager
    def _explorer_logged(self, tool, operation, purpose, payload):
        """Record the call in the explorer log, whatever happens to it.

        Yields the dict of values of the log line, for the tool to complete.
        """
        values = {
            "tool": tool,
            "operation": operation,
            "purpose": purpose,
            "payload": payload,
            "state": "done",
        }
        start = time.monotonic()
        try:
            yield values
        except Exception as error:
            values["state"] = "failed"
            values["error"] = str(error.args[0] if error.args else error) or repr(error)
            raise
        finally:
            values["duration_ms"] = int((time.monotonic() - start) * 1000)
            self.env["pms.ai.explorer.log"]._explorer_record(values)
