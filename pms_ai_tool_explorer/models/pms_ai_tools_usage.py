import json
from collections import defaultdict
from datetime import datetime, time, timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.pms_ai_tool.tools import guarded_tool

from ..explorer import truncate_text
from .pms_ai_tools_explorer import GROUP_ADMIN, PURPOSE_SCHEMA

DEFAULT_DAYS = 30
MAX_DAYS = 366
MAX_PATTERNS = 100
DEFAULT_PATTERNS = 30
EXAMPLE_CHARS = 600
SAMPLE_PURPOSES = 3
MAX_RELATIONS = 10


class PmsAiTools(models.AbstractModel):
    _inherit = "pms.ai.tools"

    @api.model
    def _explorer_local(self, value):
        return fields.Datetime.context_timestamp(self, value).isoformat(
            timespec="minutes"
        )

    @api.model
    def _explorer_usage_patterns(self, logs, users):
        patterns = {}
        for log in logs:
            key = (log.tool, log.fingerprint or log.operation or "")
            pattern = patterns.get(key)
            if not pattern:
                pattern = patterns[key] = {
                    "tool": log.tool,
                    "operation": log.operation or "",
                    "fingerprint": log.fingerprint or "",
                    "calls": 0,
                    "failed": 0,
                    "people": set(),
                    "first": log.create_date,
                    "last": log.create_date,
                    "purposes": [],
                    "example": truncate_text(log.payload or "", EXAMPLE_CHARS),
                    "relations": set(),
                    "duration": 0,
                }
            pattern["calls"] += 1
            pattern["failed"] += log.state == "failed"
            pattern["people"].add(users[log.user_id.id])
            pattern["first"] = min(pattern["first"], log.create_date)
            pattern["last"] = max(pattern["last"], log.create_date)
            purpose = " ".join((log.purpose or "").split())
            if (
                purpose
                and purpose not in pattern["purposes"]
                and len(pattern["purposes"]) < SAMPLE_PURPOSES
            ):
                pattern["purposes"].append(truncate_text(purpose, 300))
            for relation in (log.relations or "").split(","):
                if relation.strip():
                    pattern["relations"].add(relation.strip())
            pattern["duration"] += log.duration_ms
        rows = []
        for pattern in patterns.values():
            rows.append(
                {
                    "tool": pattern["tool"],
                    "operation": pattern["operation"],
                    "fingerprint": pattern["fingerprint"],
                    "calls": pattern["calls"],
                    "failed": pattern["failed"],
                    "people": sorted(pattern["people"]),
                    "first": self._explorer_local(pattern["first"]),
                    "last": self._explorer_local(pattern["last"]),
                    "purposes": pattern["purposes"],
                    "example": pattern["example"],
                    "relations": sorted(pattern["relations"])[:MAX_RELATIONS],
                    "average_ms": pattern["duration"] // pattern["calls"],
                }
            )
        rows.sort(key=lambda row: (-len(row["people"]), -row["calls"], row["last"]))
        return rows

    @guarded_tool(
        input_schema={
            "date_from": {"type": "string", "format": "date"},
            "date_to": {"type": "string", "format": "date"},
            "tool": {
                "type": "string",
                "enum": ["schema", "code", "sql", "usage", "write", "undo"],
            },
            "login": {
                "type": "string",
                "maxLength": 100,
                "description": "Only the calls of this user (login).",
            },
            "limit": {"type": "integer", "minimum": 1, "maximum": MAX_PATTERNS},
            "purpose": PURPOSE_SCHEMA,
        },
        output_schema={
            "patterns": {"type": "array", "items": {"type": "object"}},
            "calls_by_tool": {"type": "object"},
            "calls_by_person": {"type": "object"},
        },
        required_inputs=["purpose"],
    )
    def _ai_explorer_usage(
        self, purpose, date_from=None, date_to=None, tool=None, login=None, limit=None
    ):
        payload = json.dumps(
            {"date_from": date_from, "date_to": date_to, "tool": tool, "login": login},
            default=str,
        )
        with self._explorer_logged("usage", "patterns", purpose, payload):
            self._explorer_check_group(GROUP_ADMIN)
            date_to = date_to or fields.Date.context_today(self)
            date_from = date_from or date_to - timedelta(days=DEFAULT_DAYS - 1)
            period = self._ai_check_period(date_from, date_to, MAX_DAYS)
            start = datetime.combine(date_from, time.min)
            end = datetime.combine(date_to + timedelta(days=1), time.min)
            domain = [("create_date", ">=", start), ("create_date", "<", end)]
            if tool:
                domain.append(("tool", "=", tool))
            if login:
                user = (
                    self.env["res.users"]
                    .sudo()
                    .with_context(active_test=False)
                    .search([("login", "=", login)], limit=1)
                )
                if not user:
                    raise UserError(_("There is no user with the login %s.") % login)
                domain.append(("user_id", "=", user.id))
            logs = self.env["pms.ai.explorer.log"].sudo().search(domain)
            users = {
                user.id: user.login
                for user in logs.mapped("user_id")
                .sudo()
                .with_context(active_test=False)
            }
            patterns = self._explorer_usage_patterns(logs, users)
            calls_by_tool = defaultdict(int)
            calls_by_person = defaultdict(int)
            for log in logs:
                calls_by_tool[log.tool] += 1
                calls_by_person[users[log.user_id.id]] += 1
            shown = min(limit or DEFAULT_PATTERNS, MAX_PATTERNS)
            warnings = []
            if len(patterns) > shown:
                warnings.append(
                    _("Only the %(shown)s first of %(total)s patterns are shown.")
                    % {"shown": shown, "total": len(patterns)}
                )
            return {
                "summary": _("%(calls)s calls in %(patterns)s patterns.")
                % {"calls": len(logs), "patterns": len(patterns)},
                "period": period,
                "definitions": [
                    _(
                        "A pattern groups the calls that only differ in their values "
                        "(another hotel, another month). Patterns asked by several "
                        "people, or for several weeks, are candidates for a specific "
                        "tool."
                    )
                ],
                "warnings": warnings,
                "result": {
                    "patterns": patterns[:shown],
                    "calls_by_tool": dict(calls_by_tool),
                    "calls_by_person": dict(calls_by_person),
                },
            }
