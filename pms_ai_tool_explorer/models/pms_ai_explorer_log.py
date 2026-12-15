import logging
from datetime import timedelta

from odoo import SUPERUSER_ID, api, fields, models

_logger = logging.getLogger(__name__)

PARAM_LOG_RETENTION_DAYS = "pms_ai_tool_explorer.log_retention_days"
DEFAULT_LOG_RETENTION_DAYS = 365
PARAM_EXPORT_RETENTION_DAYS = "pms_ai_tool_explorer.export_retention_days"
DEFAULT_EXPORT_RETENTION_DAYS = 7
# Description of the CSV attachments of explorer_sql, to purge them.
EXPORT_MARKER = "pms_ai_tool_explorer export"
TEXT_LIMITS = {
    "payload": 20000,
    "purpose": 2000,
    "error": 4000,
    "relations": 2000,
    "operation": 200,
    "effects": 20000,
    "record_ids": 2000,
}


class PmsAiExplorerLog(models.Model):
    """One call to an explorer tool: what was asked, why, and how it went.

    It keeps the question of the person (``purpose``) and the query or the
    operation, never the data returned. It is what the team reads to turn
    the questions asked again and again into specific tools.
    """

    _name = "pms.ai.explorer.log"
    _description = "AI explorer call"
    _order = "create_date desc, id desc"
    _rec_name = "operation"

    user_id = fields.Many2one(
        "res.users", required=True, index=True, readonly=True, ondelete="restrict"
    )
    tool = fields.Selection(
        [
            ("schema", "Schema"),
            ("code", "Code"),
            ("sql", "SQL"),
            ("usage", "Usage"),
            ("write", "Write"),
            ("undo", "Undo"),
        ],
        required=True,
        index=True,
        readonly=True,
    )
    operation = fields.Char(readonly=True)
    purpose = fields.Text(
        readonly=True, help="The question of the person, as the AI client sent it."
    )
    payload = fields.Text(readonly=True, help="The query or the arguments of the call.")
    fingerprint = fields.Char(
        index=True,
        readonly=True,
        help="Same for the calls that only differ in their values.",
    )
    relations = fields.Char(
        readonly=True, help="Tables, models or modules that the call touched."
    )
    row_count = fields.Integer(string="Rows", readonly=True)
    truncated = fields.Boolean(readonly=True)
    plan_cost = fields.Float(readonly=True, help="Cost estimated by PostgreSQL.")
    duration_ms = fields.Integer(string="Duration (ms)", readonly=True)
    state = fields.Selection(
        [
            ("done", "Done"),
            ("preview", "Preview"),
            ("applied", "Applied"),
            ("undone", "Undone"),
            ("failed", "Failed"),
        ],
        required=True,
        default="done",
        index=True,
        readonly=True,
        help="Preview: a change simulated and undone, waiting for the OK of the "
        "person. Applied: a confirmed change. Undone: an applied change put back "
        "by explorer_undo.",
    )
    model_name = fields.Char(string="Model", index=True, readonly=True)
    record_ids = fields.Char(
        string="Records", readonly=True, help="Ids of the records of the change."
    )
    mode = fields.Selection(
        [("normal", "Normal"), ("silent", "Silent")],
        readonly=True,
        help="Silent: no notification rule or automation ran, and nothing could "
        "leave Odoo.",
    )
    changes = fields.Text(
        readonly=True,
        help="What explorer_undo needs to put the change back (JSON): the values "
        "before and after, and the records created.",
    )
    effects = fields.Text(
        readonly=True,
        help="What the change did or would do beyond its records (JSON): "
        "notification rules, automations, emails, jobs, connections...",
    )
    undo_of_id = fields.Many2one(
        "pms.ai.explorer.log",
        string="Undoes",
        readonly=True,
        ondelete="set null",
        help="The change that this undo put back.",
    )
    error = fields.Text(readonly=True)
    attachment_id = fields.Many2one(
        "ir.attachment", string="Export", readonly=True, ondelete="set null"
    )

    @api.model
    def _explorer_record(self, values):
        """Write a log line in a transaction of its own.

        The call it records may fail, and the read tools run in a read-only
        savepoint: the line must not depend on the transaction of the call.
        A failure to log never hides the outcome of the call.
        """
        values = dict(values, user_id=values.get("user_id") or self.env.uid)
        for name, limit in TEXT_LIMITS.items():
            text = values.get(name)
            if text and len(text) > limit:
                values[name] = text[: limit - 1] + "…"
        try:
            with self.env.registry.cursor() as cr:
                env = api.Environment(cr, SUPERUSER_ID, {})
                return env[self._name].create(values).id
        except Exception:
            _logger.exception("AI explorer: the call could not be logged")
            return False

    @api.model
    def _cron_purge(self):
        params = self.env["ir.config_parameter"].sudo()
        now = fields.Datetime.now()
        days = int(
            params.get_param(PARAM_LOG_RETENTION_DAYS, DEFAULT_LOG_RETENTION_DAYS)
        )
        self.sudo().search([("create_date", "<", now - timedelta(days=days))]).unlink()
        export_days = int(
            params.get_param(PARAM_EXPORT_RETENTION_DAYS, DEFAULT_EXPORT_RETENTION_DAYS)
        )
        self.env["ir.attachment"].sudo().search(
            [
                ("description", "=", EXPORT_MARKER),
                ("create_date", "<", now - timedelta(days=export_days)),
            ]
        ).unlink()
