"""Generic changes of the explorer, made as the person.

``explorer_write`` creates, changes, archives or restores records, calls an
action method or runs a wizard; ``explorer_undo`` puts back what a change of
``explorer_write`` did, when nobody changed it since.

Both build their preview by making the change for real inside a savepoint
that is always rolled back (``simulate`` of the guard), under a watch
(``..watch``) that keeps it inside Odoo and notes what else it would do. The
confirmation repeats the change for real, as the person: with their access
rights, their record rules and their companies, never as the superuser.
"""

import json
import logging
import re
import time
from datetime import date, datetime, timedelta

import psycopg2

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.models import check_method_name

from odoo.addons.pms_ai_tool.tools import guarded_tool

from ..explorer import fingerprint, truncate_text
from ..watch import (
    OUTBOX_MODELS,
    CursorEndBlocked,
    NetworkBlocked,
    new_precommit_work,
    precommit_snapshot,
    watching,
)
from .pms_ai_tools_explorer import GROUP_ADMIN, PURPOSE_SCHEMA

_logger = logging.getLogger(__name__)

GROUP_WRITE = "pms_ai_tool_explorer.group_explorer_write"
PARAM_MAX_RECORDS = "pms_ai_tool_explorer.max_records"
PARAM_DENIED_MODELS = "pms_ai_tool_explorer.write_denied_models"
PARAM_EXTRA_METHODS = "pms_ai_tool_explorer.write_extra_methods"
PARAM_BLOCKED_SEQUENCES = "pms_ai_tool_explorer.simulation_blocked_sequence_codes"
DEFAULT_MAX_RECORDS = 50
HARD_MAX_RECORDS = 200
# Traveller reports and simplified invoices of the shops: numbers that must
# not have gaps and that a rolled back simulation would spend anyway.
DEFAULT_BLOCKED_SEQUENCES = "pms.checkin.partner,pos.config.simplified_invoice"
WRITE_TIMEOUT_MS = 60000

OPERATIONS = ("create", "write", "archive", "unarchive", "call", "wizard")
# Models that the explorer never changes: settings, users and access,
# messages, keys and logs of the AI tools, jobs, channel managers and
# certificates. A system parameter can add prefixes, never remove these.
DENIED_MODEL_PREFIXES = (
    "ir.",
    "res.users",
    "res.groups",
    "res.company",
    "res.config",
    "base.",
    "mail.",
    "fetchmail.",
    "payment.",
    "iap.",
    "auth",
    "mcp.",
    "ai.",
    "pms.ai.",
    "sql.",
    "queue.",
    "bus.",
    "bookai.",
    # Channel managers: their backends (keys and settings), WuBook (connected
    # to the OTAs) and the generic connect wizard, which can bind to WuBook.
    # The mapping of Channex is left open: a property sells nothing there
    # until its OTAs are connected in Channex's own screen.
    "channel.backend",
    "channel.connect.",
    "channel.wubook.",
    "channel.channex.backend",
    "l10n.es.aeat.certificate",
)
ALLOWED_MODELS = frozenset({"mail.activity"})
METHOD_PATTERN = re.compile(r"(?:action|button)_[a-z0-9_]+")
DENIED_METHODS = frozenset(
    {
        "unlink",
        "write",
        "create",
        "load",
        "export_data",
        "copy_data",
        "name_create",
        "sudo",
    }
)
DENIED_METHOD_WORDS = ("unlink", "delete")
# Actions of Channex that talk to it at once, so that a simulation with the
# network closed cannot run them. Their preview describes them without running
# them, the confirmation runs them for real, and they cannot be undone. Only
# Channex, and only these two: a property sells nothing there until its OTAs
# are connected in Channex's own screen.
CONNECT_ACTION = ("channel.connect.wizard", "action_connect")
SYNC_ALL_ACTION = ("channel.channex.backend", "action_channex_sync_all")
UNSIMULATED_ACTIONS = frozenset({CONNECT_ACTION, SYNC_ALL_ACTION})
CHANNEX_BACKEND = "channel.channex.backend"
CHANNEX_PROPERTY_BINDING = "channel.channex.pms.property"
CONTEXT_KEYS = frozenset(
    {"active_model", "active_id", "active_ids", "lang", "tz", "allowed_company_ids"}
)
MAGIC_FIELDS = frozenset(
    {
        "id",
        "create_uid",
        "create_date",
        "write_uid",
        "write_date",
        "__last_update",
        "display_name",
    }
)
SKIPPED_FIELD_PREFIXES = ("message_", "activity_", "website_message")
SKIPPED_FIELD_TYPES = frozenset(
    {"binary", "one2many", "properties", "properties_definition"}
)
MAX_SHOWN_RECORDS = 50
MAX_SHOWN_CREATED = 5
MAX_SHOWN_TEXT = 300
MAX_SAMPLES = 5
NOW_MARK = "<now>"
COMPUTED_MARK = "<computed>"
SAMPLE_FIELDS = (
    "name",
    "subject",
    "email_to",
    "method_name",
    "channel",
    "number",
    "state",
)
# Work queued for the commit that talks to the outside: channel managers,
# door locks and the push to the booking engine.
LEAKING_WORK = re.compile(
    r"connector_|smartlock|push_window|channex|wubook|bookai|neobookings", re.I
)
# What that work does, by the module that queued it (first match wins).
WORK_LABELS = (
    ("wubook", "export to WuBook"),
    ("channex", "export to Channex"),
    ("smartlock", "door codes of the smart locks"),
    ("push_window", "push to the booking engine"),
    ("neobookings", "push to the booking engine"),
    ("bookai", "BookAI"),
)

PREVIEW_DEFINITIONS = [
    "Nothing has been saved: the change was made in a simulation and undone.",
    "changes lists, per record, the fields whose value changes (before and "
    "after), including what Odoo recalculates. Records created by the change "
    "appear as 'new <model> #n'.",
    "effects lists what the change would do beyond its records. With "
    "mode=normal, the notification rules and the automations listed run when "
    "the change is confirmed; with mode=silent they do not, and the change is "
    "refused if anything would leave Odoo.",
]

WRITE_INPUTS = {
    "operation": {
        "type": "string",
        "enum": list(OPERATIONS),
        "description": "create: new records from values_json (an object or a "
        "list of objects). write: values_json on record_ids or the records of "
        "domain_json. archive / unarchive: those records. call: an action "
        "method (action_*, button_*) on those records. wizard: create the "
        "wizard model with values_json, with active_model and active_ids in "
        "context_json, and call its method.",
    },
    "model": {
        "type": "string",
        "maxLength": 128,
        "description": "Technical name of the model: pms.folio, res.partner, "
        "account.payment.register...",
    },
    "record_ids": {
        "type": "array",
        "maxItems": HARD_MAX_RECORDS,
        "items": {"type": "integer"},
        "description": "Ids of the records to change. Preferred over domain_json.",
    },
    "domain_json": {
        "type": "string",
        "maxLength": 4000,
        "description": 'Odoo domain as JSON, e.g. [["state", "=", "draft"]]. It '
        "must match at most the record limit (50 by default).",
    },
    "values_json": {
        "type": "string",
        "maxLength": 20000,
        "description": "Field values as a JSON object. Many2one: the id. "
        "Many2many and one2many: Odoo commands, e.g. [[4, 12]] to link or "
        "[[6, 0, [1, 2]]] to replace; commands that delete are refused.",
    },
    "method": {
        "type": "string",
        "maxLength": 128,
        "description": "For call and wizard: the method, e.g. action_cancel. "
        "explorer_schema (model) lists the action methods of a model.",
    },
    "args_json": {
        "type": "string",
        "maxLength": 4000,
        "description": "Positional arguments of the method, as a JSON list.",
    },
    "kwargs_json": {
        "type": "string",
        "maxLength": 4000,
        "description": "Keyword arguments of the method, as a JSON object.",
    },
    "context_json": {
        "type": "string",
        "maxLength": 2000,
        "description": "Context as a JSON object. Accepted keys: active_model, "
        "active_id, active_ids, lang, tz, allowed_company_ids, and default_* "
        "for wizards.",
    },
    "mode": {
        "type": "string",
        "enum": ["normal", "silent"],
        "description": "normal (default): everything runs as in the screen, "
        "notifications included. silent: for fixing data; no notification rule "
        "or automation runs, and the change is refused if anything would leave "
        "Odoo (emails, jobs, channel exports, door codes, connections).",
    },
    "purpose": PURPOSE_SCHEMA,
}

WRITE_OUTPUT = {
    "operation": {"type": "string"},
    "model": {"type": "string"},
    "mode": {"type": "string"},
    "records": {"type": "integer"},
    "changes": {"type": "array"},
    "created": {"type": "object"},
    "created_values": {"type": "array"},
    "other_changes": {"type": "object"},
    "deleted": {"type": "object"},
    "effects": {"type": "object"},
    "log_id": {"type": "integer"},
    "undoable": {"type": "boolean"},
}


def model_denied(model_name, extra_prefixes=()):
    """Whether the explorer refuses to change ``model_name``."""
    prefixes = DENIED_MODEL_PREFIXES + tuple(
        prefix.strip() for prefix in extra_prefixes if prefix and prefix.strip()
    )
    return model_name not in ALLOWED_MODELS and model_name.startswith(prefixes)


class ExplorerRefusal(UserError):
    """A change refused by the explorer itself, with its own explanation."""


def _plain(value):
    """A value read with ``load=None``, as plain JSON data."""
    if isinstance(value, datetime):
        return fields.Datetime.to_string(value)
    if isinstance(value, date):
        return fields.Date.to_string(value)
    if isinstance(value, tuple):
        return list(value)
    if isinstance(value, float):
        # Recomputed amounts carry binary noise (256.34000000000003).
        return round(value, 6)
    return value


def _shown(value):
    if isinstance(value, str) and len(value) > MAX_SHOWN_TEXT:
        return value[: MAX_SHOWN_TEXT - 1] + "…"
    return value


class PmsAiTools(models.AbstractModel):
    _inherit = "pms.ai.tools"

    # Checks of the request

    @api.model
    def _explorer_write_check_access(self):
        if self.env.su:
            raise AccessError(
                _("The explorer changes data as the person, never as the superuser.")
            )
        self._explorer_check_group(GROUP_WRITE)

    @api.model
    def _explorer_max_records(self):
        limit = self._explorer_param(PARAM_MAX_RECORDS, DEFAULT_MAX_RECORDS)
        return max(1, min(int(limit), HARD_MAX_RECORDS))

    @api.model
    def _explorer_json(self, name, text, kinds, default):
        if text in (None, ""):
            return default
        try:
            value = json.loads(text)
        except ValueError as error:
            raise UserError(
                _("%(name)s is not valid JSON: %(error)s")
                % {"name": name, "error": error}
            ) from None
        if not isinstance(value, kinds):
            raise UserError(
                _("%(name)s has the wrong JSON type: %(kinds)s expected.")
                % {
                    "name": name,
                    "kinds": " or ".join(
                        "object" if kind is dict else "list" for kind in kinds
                    ),
                }
            )
        return value

    @api.model
    def _explorer_check_model_name(self, model_name, unsimulated=False):
        """Refuse the models that the explorer never changes, except for the
        target of an action of ``UNSIMULATED_ACTIONS``."""
        if model_name not in self.env:
            raise UserError(_("There is no model %s.") % model_name)
        extra = (self._explorer_param(PARAM_DENIED_MODELS, "") or "").split(",")
        if not unsimulated and model_denied(model_name, extra):
            raise AccessError(
                _("The explorer cannot change the model %s.") % model_name
            )
        return self.env[model_name]

    @api.model
    def _explorer_write_model(self, model_name, operation, unsimulated=False):
        model = self._explorer_check_model_name(model_name, unsimulated=unsimulated)
        if model._abstract:
            raise UserError(
                _("%s is an abstract model: it has no records.") % model_name
            )
        if not model._auto and not model._transient:
            raise UserError(
                _("%s is a report (a database view): it cannot be changed.")
                % model_name
            )
        if operation == "wizard" and not model._transient:
            raise UserError(
                _("%s is not a wizard: use another operation.") % model_name
            )
        if operation != "wizard" and model._transient:
            raise UserError(_("%s is a wizard: use the operation wizard.") % model_name)
        if operation in ("archive", "unarchive") and not model._active_name:
            raise UserError(
                _("%s cannot be archived: it has no active field.") % model_name
            )
        return model

    @api.model
    def _explorer_write_method(self, model, method, operation):
        if operation not in ("call", "wizard"):
            if method:
                raise UserError(_("method is only for the operations call and wizard."))
            return None
        if not method:
            raise UserError(_("The operation %s needs a method.") % operation)
        check_method_name(method)
        extra = {
            name.strip()
            for name in (self._explorer_param(PARAM_EXTRA_METHODS, "") or "").split(",")
            if name.strip()
        }
        allowed = (
            METHOD_PATTERN.fullmatch(method)
            or method in extra
            or f"{model._name}.{method}" in extra
        )
        lowered = method.lower()
        if (
            not allowed
            or method in DENIED_METHODS
            or lowered.startswith("with_")
            or any(word in lowered for word in DENIED_METHOD_WORDS)
        ):
            raise AccessError(
                _(
                    "The explorer only calls action methods (action_*, button_*): "
                    "%s is not allowed."
                )
                % method
            )
        if not callable(getattr(model, method, None)):
            raise UserError(
                _("The model %(model)s has no method %(method)s.")
                % {"model": model._name, "method": method}
            )
        return method

    @api.model
    def _explorer_write_context(self, context, operation):
        for key in context:
            if key in CONTEXT_KEYS:
                continue
            if operation == "wizard" and key.startswith("default_"):
                continue
            raise UserError(
                _(
                    "The context key %s is not accepted. Accepted: active_model, "
                    "active_id, active_ids, lang, tz, allowed_company_ids, and "
                    "default_* for wizards."
                )
                % key
            )
        companies = context.get("allowed_company_ids")
        if companies is not None:
            if not isinstance(companies, list) or set(companies) - set(
                self.env.user.company_ids.ids
            ):
                raise AccessError(
                    _("allowed_company_ids can only list companies of yours.")
                )
        if "active_model" in context:
            self._explorer_check_model_name(context["active_model"])
        active_ids = context.get("active_ids")
        if active_ids is not None and (
            not isinstance(active_ids, list)
            or not all(isinstance(item, int) for item in active_ids)
        ):
            raise UserError(_("active_ids must be a list of ids."))
        return context

    @api.model
    def _explorer_check_values(self, model, values, depth=0):
        """Refuse unknown fields, magic fields and commands that delete."""
        if not isinstance(values, dict):
            raise UserError(_("The values must be a JSON object."))
        for name, value in values.items():
            field = model._fields.get(name)
            if field is None:
                raise UserError(
                    _("The model %(model)s has no field %(field)s.")
                    % {"model": model._name, "field": name}
                )
            if name in MAGIC_FIELDS:
                raise UserError(_("The field %s is set by Odoo.") % name)
            if field.type not in ("one2many", "many2many"):
                continue
            # The vetoes hold for the records reached through the field too:
            # creating a user from a contact is changing a user.
            self._explorer_check_model_name(field.comodel_name)
            if not isinstance(value, list):
                raise UserError(
                    _("%s takes a list of Odoo commands, e.g. [[4, 12]].") % name
                )
            for command in value:
                if not isinstance(command, list | tuple) or not command:
                    raise UserError(
                        _("%s takes a list of Odoo commands, e.g. [[4, 12]].") % name
                    )
                code = command[0]
                if code == 2 or (field.type == "one2many" and code in (3, 5, 6)):
                    raise UserError(
                        _(
                            "The command %(code)s on %(field)s would delete records: "
                            "the explorer does not delete. Archive them instead."
                        )
                        % {"code": code, "field": name}
                    )
                if (
                    code in (0, 1)
                    and len(command) == 3
                    and isinstance(command[2], dict)
                    and depth < 3
                ):
                    self._explorer_check_values(
                        self.env[field.comodel_name], command[2], depth + 1
                    )
        return values

    @api.model
    def _explorer_resolve_ids(self, model, ids):
        limit = self._explorer_max_records()
        if len(ids) > limit:
            raise UserError(_("At most %s records per change: split it.") % limit)
        records = model.with_context(active_test=False).browse(ids).exists()
        missing = sorted(set(ids) - set(records.ids))
        if missing:
            raise UserError(
                _("These records of %(model)s do not exist: %(ids)s.")
                % {"model": model._name, "ids": ", ".join(map(str, missing))}
            )
        records.check_access_rights("read")
        records.check_access_rule("read")
        return records

    @api.model
    def _explorer_write_targets(self, model, operation, record_ids, domain, context):
        if operation == "create":
            if record_ids or domain:
                raise UserError(_("create takes values_json, not records."))
            return model.browse()
        if operation == "wizard":
            if record_ids or domain:
                raise UserError(
                    _("A wizard takes its records as active_ids in context_json.")
                )
            active_model = context.get("active_model")
            ids = context.get("active_ids") or (
                [context["active_id"]] if context.get("active_id") else []
            )
            if not active_model or not ids:
                return model.browse()
            return self._explorer_resolve_ids(self.env[active_model], ids)
        if bool(record_ids) == bool(domain):
            raise UserError(_("Give record_ids or domain_json, one of the two."))
        if record_ids:
            return self._explorer_resolve_ids(model, record_ids)
        limit = self._explorer_max_records()
        searched = model.with_context(active_test=operation != "unarchive")
        try:
            records = searched.search(domain, limit=limit + 1)
        except (ValueError, KeyError, TypeError, IndexError) as error:
            raise UserError(_("The domain is not valid: %s") % error) from None
        if len(records) > limit:
            raise UserError(
                _("The domain matches more than %s records: narrow it.") % limit
            )
        if not records:
            raise UserError(_("The domain matches no record."))
        return records

    @api.model
    def _explorer_write_spec(
        self,
        operation,
        model,
        mode="normal",
        record_ids=None,
        domain_json=None,
        values_json=None,
        method=None,
        args_json=None,
        kwargs_json=None,
        context_json=None,
        target_ids=None,
        **_ignored,
    ):
        """Check a request of explorer_write and resolve its records."""
        unsimulated = (
            operation in ("call", "wizard") and (model, method) in UNSIMULATED_ACTIONS
        )
        model_obj = self._explorer_write_model(model, operation, unsimulated)
        context = self._explorer_write_context(
            self._explorer_json("context_json", context_json, (dict,), {}), operation
        )
        method = self._explorer_write_method(model_obj, method, operation)
        args = self._explorer_json("args_json", args_json, (list,), [])
        kwargs = self._explorer_json("kwargs_json", kwargs_json, (dict,), {})
        if (args or kwargs) and operation not in ("call", "wizard"):
            raise UserError(_("args_json and kwargs_json are only for methods."))
        domain = self._explorer_json("domain_json", domain_json, (list,), [])
        if operation == "create":
            values = self._explorer_json("values_json", values_json, (dict, list), {})
            values = [values] if isinstance(values, dict) else values
            if not values:
                raise UserError(_("create needs values_json."))
            if len(values) > self._explorer_max_records():
                raise UserError(
                    _("At most %s records per change: split it.")
                    % self._explorer_max_records()
                )
            for item in values:
                self._explorer_check_values(model_obj, item)
        elif operation in ("write", "wizard"):
            values = self._explorer_json("values_json", values_json, (dict,), {})
            if operation == "write" and not values:
                raise UserError(_("write needs values_json."))
            self._explorer_check_values(model_obj, values)
        else:
            if values_json:
                raise UserError(_("values_json is only for create, write and wizard."))
            values = {}
        if target_ids is not None:
            # A confirmed change acts on the records that its preview resolved.
            target_model = (
                self.env[context["active_model"]]
                if operation == "wizard" and target_ids
                else model_obj
            )
            targets = self._explorer_resolve_ids(target_model, target_ids)
        else:
            targets = self._explorer_write_targets(
                model_obj, operation, record_ids or [], domain, context
            )
        spec = {
            "operation": operation,
            "model": model,
            "method": method,
            "values": values,
            "args": args,
            "kwargs": kwargs,
            "context": context,
            "mode": mode or "normal",
            "targets": targets,
            "domain": domain,
            "unsimulated": unsimulated,
        }
        if unsimulated:
            spec["described"] = self._explorer_check_unsimulated(spec)
        return spec

    @api.model
    def _explorer_check_unsimulated(self, spec):
        """Narrow down an action of ``UNSIMULATED_ACTIONS`` to Channex and
        return what its preview shows, which also binds the confirmation."""
        if spec["mode"] != "normal":
            raise UserError(
                _("This action talks to Channex at once: it has no silent mode.")
            )
        if spec["args"] or spec["kwargs"]:
            raise UserError(_("This action takes no arguments."))
        if (spec["model"], spec["method"]) == SYNC_ALL_ACTION:
            backend = spec["targets"]
            if len(backend) != 1:
                raise UserError(_("Synchronise one Channex backend at a time."))
            return {
                "backend": backend.display_name,
                "backend_id": backend.id,
                "property": backend.pms_property_id.display_name,
                "property_connected": bool(
                    self.env[CHANNEX_PROPERTY_BINDING].search_count(
                        [("backend_id", "=", backend.id)]
                    )
                ),
                "last_full_sync": _plain(backend.channex_full_sync_date),
                "exports_disabled": backend.export_disabled,
                "stamp": _plain(backend.write_date),
            }
        values = spec["values"]
        if values.get("res_model") != "pms.property":
            raise UserError(
                _(
                    "Through the explorer only properties are connected to Channex: "
                    "room types follow on their own, and a pricelist is connected "
                    "by creating its channel.channex.product.pricelist."
                )
            )
        prop = self.env["pms.property"].browse(values.get("res_id") or 0).exists()
        if not prop:
            raise UserError(_("There is no property %s.") % values.get("res_id"))
        prop.check_access_rights("write")
        prop.check_access_rule("write")
        backend = (
            self.env["channel.backend"].browse(values.get("backend_id") or 0).exists()
        )
        vendor = backend.child_id if backend else None
        if not vendor or vendor._name != CHANNEX_BACKEND:
            raise AccessError(
                _("Through the explorer, properties are only connected to Channex.")
            )
        if values.get("mode") not in ("new", "manual"):
            raise UserError(
                _(
                    "mode must be new (the property is created on Channex now) or "
                    "manual (bound to the Channex property whose id is given in "
                    "manual_external_id)."
                )
            )
        if values["mode"] == "manual" and not values.get("manual_external_id"):
            raise UserError(_("mode manual needs manual_external_id."))
        return {
            "property": prop.display_name,
            "property_id": prop.id,
            "backend": backend.display_name,
            "backend_id": backend.id,
            "mode": values["mode"],
            "manual_external_id": values.get("manual_external_id"),
            "already_connected": bool(
                self.env[CHANNEX_PROPERTY_BINDING].search_count(
                    [("odoo_id", "=", prop.id), ("backend_id", "=", vendor.id)]
                )
            ),
            "stamp": [_plain(prop.write_date), _plain(vendor.write_date)],
        }

    @api.model
    def _explorer_unsimulated_preview(self, spec):
        """The preview of an action that talks to Channex at once: what it will
        do and on what, without running it."""
        described = spec["described"]
        if (spec["model"], spec["method"]) == SYNC_ALL_ACTION:
            action = (
                _(
                    "Synchronise everything with Channex for %s: the property, its "
                    "room types, the rate plans of the pricelists sold and the "
                    "channels are sent now, and every night of availability, rates "
                    "and restrictions is queued. In production Channex takes it once "
                    "a day."
                )
                % described["property"]
            )
        elif described["mode"] == "new":
            action = (
                _(
                    "Connect %(property)s to Channex (%(backend)s), creating the "
                    "property there now."
                )
                % described
            )
        else:
            action = _(
                "Connect %(property)s to the Channex property %(external)s "
                "(%(backend)s), without sending anything."
            ) % dict(described, external=described["manual_external_id"])
        result = {
            "operation": spec["operation"],
            "model": spec["model"],
            "method": spec["method"],
            "mode": "normal",
            "records": len(spec["targets"]),
            "changes": [],
            "created": {},
            "created_values": [],
            "other_changes": {},
            "deleted": {},
            "effects": {},
            "unsimulated": True,
            "action": action,
            "described": {k: v for k, v in described.items() if k != "stamp"},
        }
        return {
            "summary": _("Preview without running it: %s") % action,
            "definitions": [
                "This action talks to Channex at once, so the preview does not run "
                "it: there is no diff of fields. The confirmation runs it for real.",
            ],
            "warnings": [
                _(
                    "This action talks to Channex at once and cannot be undone. "
                    "Confirm it only if that is what the person wants."
                )
            ],
            "result": result,
            "binding": {
                "unsimulated": [spec["model"], spec["method"]],
                "values": spec["values"],
                "targets": [spec["targets"]._name, spec["targets"].ids],
                "described": described,
            },
            "plan": {"target_ids": spec["targets"].ids},
        }

    @api.model
    def _explorer_write_fingerprint(self, spec):
        values = spec["values"]
        keys = sorted(
            {key for item in values for key in item}
            if isinstance(values, list)
            else values
        )
        domain_shape = [
            f"{term[0]} {term[1]}"
            for term in spec["domain"]
            if isinstance(term, list | tuple) and len(term) == 3
        ]
        return fingerprint(
            spec["operation"],
            spec["model"],
            spec["method"] or "",
            ",".join(keys),
            ";".join(domain_shape),
        )

    # Running a change

    @api.model
    def _explorer_write_run(self, spec, targets):
        """Make the change. Returns what the method returned and the records
        that the change itself created (not those created along the way)."""
        operation = spec["operation"]
        model = self.env[spec["model"]].with_context(**spec["context"])
        records = targets.with_context(**spec["context"])
        nothing = self.env[spec["model"]].browse()
        if operation == "create":
            created = model.create(spec["values"])
            return created, created
        if operation == "write":
            return records.write(spec["values"]), nothing
        if operation == "restore":
            for record_id, values in spec["values"].items():
                records.browse(int(record_id)).write(values)
            return True, nothing
        if operation == "archive":
            return records.action_archive(), nothing
        if operation == "unarchive":
            return records.with_context(active_test=False).action_unarchive(), nothing
        if operation == "call":
            method = getattr(records, spec["method"])
            return method(*spec["args"], **spec["kwargs"]), nothing
        wizard = model.create(spec["values"])
        method = getattr(wizard, spec["method"])
        return method(*spec["args"], **spec["kwargs"]), nothing

    @api.model
    def _explorer_run_commit_work(self, cr):
        """Run now, under the watch, what the change queued for the commit.

        Channel managers and door locks queue their work for the commit and
        only then decide whether anything has to be sent (a property that is
        not connected sends nothing). Running it here shows what the change
        really sends: the jobs it creates and the connections it attempts. In
        a simulation it is undone with the rest; in a confirmed change it is
        the same work the commit would have done.
        """
        self.env.flush_all()
        cr.precommit.run()
        self.env.flush_all()

    @api.model
    def _explorer_failure(self, error, watch):
        """A plain message for an error raised by the code of the change."""
        if isinstance(error, ExplorerRefusal):
            return error
        if not isinstance(error, UserError):
            _logger.warning("AI explorer: the change failed", exc_info=True)
        if watch is not None and watch.cursor_ends:
            return UserError(
                _(
                    "The change was stopped: the code of Odoo tried to %s the "
                    "transaction in the middle, and the explorer cannot do that "
                    "safely. Nothing was saved; do it from the screen."
                )
                % watch.cursor_ends[0]
            )
        if watch is not None and watch.network and watch.silenced:
            return UserError(
                _(
                    "The change was stopped: it connects to the outside at once "
                    "(%s), which is blocked while it is checked. Nothing was "
                    "saved. It is probably a notification or an integration that "
                    "sends immediately; do it from the screen if it must happen."
                )
                % ", ".join(sorted(set(watch.network)))
            )
        if isinstance(error, UserError):
            return error
        if isinstance(error, psycopg2.Error):
            text = (getattr(error, "pgerror", None) or str(error)).strip()
            return UserError(
                _("The database refused the change: %s")
                % truncate_text(" ".join(text.splitlines()[:2]), 500)
            )
        if isinstance(error, NetworkBlocked | CursorEndBlocked):
            return UserError(_("The change was stopped: %s") % error)
        return UserError(
            _("Odoo refused the change: %s")
            % truncate_text(str(error) or repr(error), 500)
        )

    @api.model
    def _explorer_diff_fields(self, records):
        if not records:
            return []
        names = []
        for name in records.check_field_access_rights("read", None):
            field = records._fields[name]
            if (
                name in MAGIC_FIELDS
                or name.startswith(SKIPPED_FIELD_PREFIXES)
                or not field.store
                or field.type in SKIPPED_FIELD_TYPES
            ):
                continue
            names.append(name)
        return names

    @api.model
    def _explorer_snapshot(self, records, field_names):
        records = records.with_context(active_test=False).exists()
        if not records or not field_names:
            return {}
        rows = records.read(field_names, load=None)
        return {
            row["id"]: {name: _plain(row.get(name)) for name in field_names}
            for row in rows
        }

    @api.model
    def _explorer_placeholders(self, watch):
        mapping = {}
        for model_name, ids in watch.created.items():
            for index, record_id in enumerate(ids, 1):
                mapping[(model_name, record_id)] = f"new {model_name} #{index}"
        return mapping

    @api.model
    def _explorer_normalize(self, model, name, value, placeholders, window=None):
        """A value with the records created shown as 'new <model> #n'.

        With ``window`` (the time span of the simulation), the value as the
        confirmation compares it, stable between two runs of the same change:
        a moment that Odoo sets during the change (not given by the person)
        is replaced by a mark, as it differs from one run to the next.
        """
        field = model._fields.get(name)
        if field is None or value in (None, False):
            return value
        if field.type == "datetime" and window and isinstance(value, str):
            moment = fields.Datetime.to_datetime(value)
            return NOW_MARK if window[0] <= moment <= window[1] else COMPUTED_MARK
        if field.type == "many2one" and isinstance(value, int):
            return placeholders.get((field.comodel_name, value), value)
        if field.type == "many2many" and isinstance(value, list):
            return [
                placeholders.get((field.comodel_name, item), item) for item in value
            ]
        return value

    @api.model
    def _explorer_value_name(self, model, name, value):
        """Readable form of a relational value, for the person."""
        field = model._fields.get(name)
        if not field or field.type not in ("many2one", "many2many") or not value:
            return _shown(value)
        comodel = self.env[field.comodel_name]

        def label(item):
            if not isinstance(item, int):
                return item
            try:
                return f"{comodel.browse(item).display_name} ({item})"
            except Exception:  # noqa: BLE001 - a name is only a convenience
                return item

        if isinstance(value, list):
            return [label(item) for item in value]
        return label(value)

    @api.model
    def _explorer_changes(
        self, model, names, before, after, placeholders, window, user_fields
    ):
        """Per record, the fields whose value changes: for the token and shown."""
        bound, shown = {}, []
        for record_id, values in after.items():
            old = before.get(record_id, {})
            fields_changed = {}
            fields_bound = {}
            for name, value in values.items():
                if old.get(name) == value:
                    continue
                fields_changed[name] = [
                    old.get(name),
                    self._explorer_normalize(model, name, value, placeholders),
                ]
                fields_bound[name] = [
                    old.get(name),
                    self._explorer_normalize(
                        model,
                        name,
                        value,
                        placeholders,
                        None if name in user_fields else window,
                    ),
                ]
            if not fields_changed:
                continue
            bound[str(record_id)] = fields_bound
            if len(shown) < MAX_SHOWN_RECORDS:
                shown.append(
                    {
                        "id": record_id,
                        "name": names.get(record_id) or str(record_id),
                        "fields": [
                            {
                                "field": name,
                                "label": model._fields[name].string,
                                "before": self._explorer_value_name(
                                    model, name, pair[0]
                                ),
                                "after": self._explorer_value_name(
                                    model, name, pair[1]
                                ),
                            }
                            for name, pair in fields_changed.items()
                        ],
                    }
                )
        for record_id in set(before) - set(after):
            bound[str(record_id)] = "deleted"
            shown.append(
                {
                    "id": record_id,
                    "name": names.get(record_id) or str(record_id),
                    "deleted": True,
                }
            )
        return bound, shown

    @api.model
    def _explorer_user_fields(self, spec):
        """Fields whose new value the person gave (not computed by Odoo)."""
        if spec["operation"] == "write":
            return set(spec["values"])
        if spec["operation"] == "restore":
            return {name for values in spec["values"].values() for name in values}
        return set()

    @api.model
    def _explorer_created_values(self, created):
        """The fields set on the first records created by a create."""
        shown = []
        if not created:
            return shown
        names = [
            name
            for name in self._explorer_diff_fields(created)
            if name not in ("active", "company_id", "currency_id")
        ]
        try:
            snapshot = self._explorer_snapshot(created, names)
        except AccessError:
            # Only shown for convenience: a record rule may hide them.
            return shown
        for record_id, values in list(snapshot.items())[:MAX_SHOWN_CREATED]:
            index = created.ids.index(record_id) + 1
            shown.append(
                {
                    "record": f"new {created._name} #{index}",
                    "fields": {
                        name: self._explorer_value_name(created, name, value)
                        for name, value in values.items()
                        if value not in (None, False, "", [])
                    },
                }
            )
        return shown

    @api.model
    def _explorer_outbox(self, watch):
        outbox = {}
        for model_name in OUTBOX_MODELS:
            ids = watch.created.get(model_name)
            if not ids or model_name not in self.env:
                continue
            model = self.env[model_name].sudo()
            sample_fields = [name for name in SAMPLE_FIELDS if name in model._fields]
            samples = []
            for row in (
                model.browse(ids[:MAX_SAMPLES]).exists().read(sample_fields, load=None)
            ):
                samples.append(
                    {
                        name: _shown(_plain(row[name]))
                        for name in sample_fields
                        if row.get(name) not in (None, False, "")
                    }
                )
            outbox[model_name] = {
                "count": len(ids),
                "what": self._explorer_outbox_what(model, ids),
                "samples": samples,
            }
        return outbox

    @api.model
    def _explorer_outbox_what(self, model, ids):
        """What the new rows of an outbox model are, in words: {words: count}."""
        if model._name != "queue.job":
            return {self._explorer_outbox_label(model._name): len(ids)}
        what = {}
        jobs = model.browse(ids).exists()
        for job in jobs.read(["channel", "model_name", "name"], load=None):
            label = self._explorer_job_label(
                job["channel"], job["model_name"], job["name"]
            )
            what[label] = what.get(label, 0) + 1
        return what

    @api.model
    def _explorer_outbox_label(self, model_name):
        """What a row of an outbox model is, in words."""
        return {
            "mail.mail": _("emails"),
            "sms.sms": _("SMS messages"),
            "pms.notification.log": _("notifications sent by the rules"),
            "lock.code": _("door codes"),
            "mailing.trace": _("messages of mass mailings"),
        }.get(model_name, model_name)

    @api.model
    def _explorer_job_labels(self):
        """(channel, what its jobs do), the most specific channels first.

        The connectors queue their exports with a generic name ("Export Odoo
        record"): their channel says what goes where.
        """
        sii = _("submission to the SII of the tax agency")
        return (
            ("root.pms.wubook.prices", _("export of prices to WuBook")),
            ("root.pms.wubook.avail", _("export of availability to WuBook")),
            ("root.pms.wubook.rules", _("export of restrictions to WuBook")),
            ("root.pms.wubook", _("exchange with WuBook")),
            (
                "root.pms.channex.ari",
                _("export of prices, availability and restrictions to Channex"),
            ),
            (
                "root.pms.channex.masters",
                _("export of room types and rate plans to Channex"),
            ),
            ("root.pms.channex", _("exchange with Channex")),
            ("root.invoice_validate_sii", sii),
            ("root.pos_order_validate_sii", sii),
        )

    @api.model
    def _explorer_job_label(self, channel, model_name, name):
        """What a queued job does, in words: by its channel, else its name."""
        channel = channel or ""
        for prefix, label in self._explorer_job_labels():
            if channel == prefix or channel.startswith(prefix + "."):
                return label
        if model_name == "lock.code":
            return _("sync of door codes with the locks")
        return name or model_name or _("queued job")

    @api.model
    def _explorer_effects(self, watch, pending, outbox, placeholders):
        """What the change did beyond its records: for the person and the token."""

        def record_ref(model_name, record_id):
            return placeholders.get((model_name, record_id), record_id)

        rules, seen = [], set()
        for rule in watch.rules:
            key = (rule["rule_id"], rule["model"], rule["record_id"])
            if key in seen:
                continue
            seen.add(key)
            rules.append(
                dict(rule, record_id=record_ref(rule["model"], rule["record_id"]))
            )
        # A change can write the same records several times (inverses,
        # onchange-like overrides): each write triggers the automation again,
        # and how many times depends on the cache. One entry per automation.
        grouped = {}
        for automation in watch.automations:
            entry = grouped.setdefault(
                (automation["automation_id"], automation["model"]),
                dict(automation, record_ids=[]),
            )
            for record_id in automation["record_ids"]:
                if record_id not in entry["record_ids"]:
                    entry["record_ids"].append(record_id)
        automations = [
            dict(
                entry,
                record_ids=[
                    record_ref(entry["model"], record_id)
                    for record_id in entry["record_ids"]
                ],
            )
            for entry in grouped.values()
        ]
        pending_labels = sorted(
            {
                next(
                    (label for key, label in WORK_LABELS if key in module.lower()),
                    module.replace("odoo.addons.", "").split(".")[0],
                )
                for module, _name in pending
                if LEAKING_WORK.search(module)
            }
        )
        effects = {
            "notification_rules": rules,
            "automations": automations,
            "outbox": outbox,
            "pending_at_commit": pending_labels,
            "network": sorted(set(watch.network)),
            "sequences": dict(sorted(watch.sequences.items())),
        }
        bound = {
            "rules": sorted(
                [rule["rule_id"], rule["model"], str(rule["record_id"])]
                for rule in rules
            ),
            "automations": sorted(
                [
                    item["automation_id"],
                    item["model"],
                    sorted(map(str, item["record_ids"])),
                ]
                for item in automations
            ),
            "outbox": {name: item["count"] for name, item in sorted(outbox.items())},
            "pending": pending_labels,
            "network": effects["network"],
            "sequences": effects["sequences"],
        }
        return effects, bound

    @api.model
    def _explorer_other_changes(self, watch, targets):
        """Records of other models (or other records) created, changed, deleted."""
        created = {
            model_name: len(ids)
            for model_name, ids in sorted(watch.created.items())
            if ids and not self.env[model_name]._transient
        }
        changed = {}
        for model_name, entry in sorted(watch.written.items()):
            ids = set(entry["ids"])
            if model_name == targets._name:
                ids -= set(targets.ids)
            ids -= set(watch.created.get(model_name, []))
            if ids:
                changed[model_name] = {
                    "records": len(ids),
                    "fields": sorted(entry["fields"]),
                }
        deleted = {
            model_name: len(ids)
            for model_name, ids in sorted(watch.deleted.items())
            if ids
        }
        return created, changed, deleted

    @api.model
    def _explorer_counts_text(self, counts):
        return ", ".join(f"{name} {count}" for name, count in counts.items()) or "-"

    @api.model
    def _explorer_leaks(self, effects):
        """Why a silent change cannot be confirmed (empty if it can)."""
        reasons = []
        for item in effects["outbox"].values():
            reasons.extend(
                f"{label} ({count})" for label, count in item["what"].items()
            )
        if effects["pending_at_commit"]:
            reasons.append(
                _("work at the commit: %s") % ", ".join(effects["pending_at_commit"])
            )
        if effects["network"]:
            reasons.append(_("connections to %s") % ", ".join(effects["network"]))
        return reasons

    @api.model
    def _explorer_returned(self, value):
        """What the method returned, as plain data."""
        if isinstance(value, models.BaseModel):
            return {"model": value._name, "ids": value.ids[:MAX_SHOWN_RECORDS]}
        if isinstance(value, dict):
            keys = ("type", "name", "res_model", "res_id", "view_mode", "url", "target")
            return {key: _shown(_plain(value[key])) for key in keys if key in value}
        if isinstance(value, bool | int | float | str) or value is None:
            return _shown(value)
        return truncate_text(repr(value), MAX_SHOWN_TEXT)

    @api.model
    def _explorer_write_simulate(self, spec):
        """Make the change in the savepoint of the preview and describe it."""
        targets = spec["targets"]
        names = {record.id: record.display_name for record in targets}
        field_names = self._explorer_diff_fields(targets)
        before = self._explorer_snapshot(targets, field_names)
        codes = [
            code.strip()
            for code in (
                self._explorer_param(PARAM_BLOCKED_SEQUENCES, DEFAULT_BLOCKED_SEQUENCES)
                or ""
            ).split(",")
            if code.strip()
        ]
        cr = self.env.cr
        queued = precommit_snapshot(cr)
        started = fields.Datetime.now() - timedelta(seconds=2)
        watch = None
        try:
            with watching(cr, "simulate", codes) as watch:
                returned, created = self._explorer_write_run(spec, targets)
                self._explorer_run_commit_work(cr)
                pending = new_precommit_work(cr, queued)
                window = (started, fields.Datetime.now() + timedelta(seconds=2))
                placeholders = self._explorer_placeholders(watch)
                after = self._explorer_snapshot(targets, field_names)
                bound_changes, shown_changes = self._explorer_changes(
                    targets,
                    names,
                    before,
                    after,
                    placeholders,
                    window,
                    self._explorer_user_fields(spec),
                )
                created_values = self._explorer_created_values(created)
                outbox = self._explorer_outbox(watch)
                effects, bound_effects = self._explorer_effects(
                    watch, pending, outbox, placeholders
                )
                created_counts, other_changes, deleted = self._explorer_other_changes(
                    watch, targets
                )
                returned = self._explorer_returned(returned)
                if isinstance(returned, dict) and "ids" in returned:
                    returned["ids"] = [
                        placeholders.get((returned["model"], item), item)
                        for item in returned["ids"]
                    ]
                if isinstance(returned, dict) and returned.get("res_id"):
                    # The action opens a record that only existed in the simulation.
                    returned["res_id"] = placeholders.get(
                        (returned.get("res_model"), returned["res_id"]),
                        returned["res_id"],
                    )
                if watch.blocked_sequences:
                    # The code caught the stop of the sequence and went on.
                    raise ExplorerRefusal(
                        _(
                            "Simulation stopped: the change would spend numbers of "
                            "%s, which must not have gaps. Nothing was saved."
                        )
                        % ", ".join(sorted(set(watch.blocked_sequences)))
                    )
        except Exception as error:
            raise self._explorer_failure(error, watch) from None
        warnings = []
        if effects["notification_rules"] and spec["mode"] == "normal":
            warnings.append(
                _(
                    "When confirmed, these notification rules run (emails or "
                    "WhatsApp to guests or staff): %s."
                )
                % ", ".join(
                    sorted({rule["rule"] for rule in effects["notification_rules"]})
                )
            )
        if effects["automations"] and spec["mode"] == "normal":
            warnings.append(
                _("When confirmed, these automated actions run: %s.")
                % ", ".join(
                    sorted({item["automation"] for item in effects["automations"]})
                )
            )
        if effects["sequences"]:
            warnings.append(
                _(
                    "The simulation spent numbers of these sequences, which are "
                    "not given back (their numbering will skip them): %s."
                )
                % ", ".join(
                    f"{label} ({count})"
                    for label, count in effects["sequences"].items()
                )
            )
        if deleted:
            warnings.append(
                _("The code of this action deletes records: %s.")
                % ", ".join(
                    f"{model_name} ({count})" for model_name, count in deleted.items()
                )
            )
        leaks = self._explorer_leaks(effects)
        if spec["mode"] == "silent" and leaks:
            warnings.append(
                _(
                    "mode=silent: this change will be refused, because something "
                    "would leave Odoo: %s. Use mode=normal if that is wanted."
                )
                % "; ".join(leaks)
            )
        elif leaks:
            warnings.append(
                _("When confirmed, this leaves Odoo: %s.") % "; ".join(leaks)
            )
        result = {
            "operation": spec["operation"],
            "model": spec["model"],
            "mode": spec["mode"],
            "records": len(targets),
            "changes": shown_changes,
            "created": created_counts,
            "created_values": created_values,
            "other_changes": other_changes,
            "deleted": deleted,
            "effects": effects,
            "returned": returned,
        }
        if spec["method"]:
            result["method"] = spec["method"]
        binding = {
            "targets": [targets._name, targets.ids],
            "changes": bound_changes,
            "created": created_counts,
            "other_changes": other_changes,
            "deleted": deleted,
            "effects": bound_effects,
        }
        if targets:
            summary = _(
                "Preview, nothing saved: %(changed)s of %(records)s records of "
                "%(model)s change and %(created)s records are created."
            ) % {
                "changed": len(bound_changes),
                "records": len(targets),
                "model": targets._name,
                "created": sum(created_counts.values()),
            }
        else:
            summary = _(
                "Preview, nothing saved: %(created)s records are created (%(detail)s)."
            ) % {
                "created": sum(created_counts.values()),
                "detail": self._explorer_counts_text(created_counts),
            }
        return {
            "summary": summary,
            "definitions": PREVIEW_DEFINITIONS,
            "warnings": warnings,
            "result": result,
            "binding": binding,
            "plan": {"target_ids": targets.ids},
        }

    @api.model
    def _explorer_undo_data(self, spec, before, after, created):
        """What explorer_undo needs to put a change back."""
        operation = spec["operation"]
        if spec.get("unsimulated"):
            return {
                "possible": False,
                "reason": _("it talked to Channex, which cannot be undone from here"),
            }
        if operation in ("call", "wizard"):
            return {
                "possible": False,
                "reason": _("calls to methods and wizards cannot be undone"),
            }
        if operation == "create":
            if not created or not created._active_name:
                return {
                    "possible": False,
                    "reason": _("the records created cannot be archived"),
                }
            return {"possible": True, "kind": "archive_created", "ids": created.ids}
        records = {
            str(record_id): {
                name: [before.get(record_id, {}).get(name), value]
                for name, value in values.items()
            }
            for record_id, values in after.items()
        }
        return {"possible": True, "kind": "restore", "records": records}

    @api.model
    def _explorer_write_execute(self, spec):
        """Make a confirmed change for real, as the person."""
        targets = spec["targets"]
        operation = spec["operation"]
        if operation in ("write", "restore"):
            values = spec["values"]
            keys = (
                {key for item in values.values() for key in item}
                if operation == "restore"
                else set(values)
            )
            undo_fields = sorted(
                key for key in keys if targets._fields[key].type != "one2many"
            )
            not_undoable = sorted(
                key for key in keys if targets._fields[key].type == "one2many"
            )
        elif operation in ("archive", "unarchive"):
            undo_fields, not_undoable = [targets._active_name], []
        else:
            undo_fields, not_undoable = [], []
        before = self._explorer_snapshot(targets, undo_fields)
        cr = self.env.cr
        queued = precommit_snapshot(cr)
        mode = "silent" if spec["mode"] == "silent" else "apply"
        watch = None
        try:
            with watching(cr, mode) as watch:
                returned, created = self._explorer_write_run(spec, targets)
                self._explorer_run_commit_work(cr)
                pending = new_precommit_work(cr, queued)
                outbox = self._explorer_outbox(watch)
                placeholders = self._explorer_placeholders(watch)
                effects, _bound = self._explorer_effects(
                    watch, pending, outbox, placeholders
                )
                if mode == "silent":
                    leaks = self._explorer_leaks(effects)
                    if leaks:
                        raise ExplorerRefusal(
                            _(
                                "mode=silent: the change was refused because "
                                "something would leave Odoo: %s. Nothing was saved."
                            )
                            % "; ".join(leaks)
                        )
                created_counts, other_changes, deleted = self._explorer_other_changes(
                    watch, targets
                )
                created_ids = {
                    model_name: list(ids) for model_name, ids in watch.created.items()
                }
                written = watch.written.get(targets._name, {}).get("ids", set())
                changed = len(set(written) & set(targets.ids))
        except Exception as error:
            raise self._explorer_failure(error, watch) from None
        after = self._explorer_snapshot(targets, undo_fields)
        undo = self._explorer_undo_data(spec, before, after, created)
        if not_undoable and undo.get("possible"):
            undo = {
                "possible": False,
                "reason": _("one2many fields cannot be put back: %s")
                % ", ".join(not_undoable),
            }
        return {
            "returned": self._explorer_returned(returned),
            "undo": undo,
            "created": created_counts,
            "created_ids": created_ids,
            "other_changes": other_changes,
            "deleted": deleted,
            "effects": effects,
            "changed": changed,
        }

    @api.model
    def _explorer_write_log(
        self, spec, purpose, payload, outcome, duration_ms, undo_of=None
    ):
        """The log line of an applied change, in the transaction of the change."""
        return (
            self.env["pms.ai.explorer.log"]
            .sudo()
            .create(
                {
                    "user_id": self.env.uid,
                    "tool": "undo" if undo_of else "write",
                    "operation": self._explorer_operation_label(spec),
                    "purpose": purpose,
                    "payload": payload,
                    "fingerprint": self._explorer_write_fingerprint(spec),
                    "relations": spec["model"],
                    "model_name": spec["model"],
                    "record_ids": ",".join(map(str, spec["targets"].ids)),
                    "row_count": len(spec["targets"]),
                    "mode": spec["mode"],
                    "state": "applied",
                    "duration_ms": duration_ms,
                    "changes": json.dumps(
                        {
                            "undo": outcome["undo"],
                            "created_ids": outcome["created_ids"],
                        },
                        default=str,
                    ),
                    "effects": json.dumps(
                        {
                            "effects": outcome["effects"],
                            "other_changes": outcome["other_changes"],
                            "deleted": outcome["deleted"],
                            "returned": outcome["returned"],
                        },
                        default=str,
                    ),
                    "undo_of_id": undo_of.id if undo_of else False,
                }
            )
        )

    @api.model
    def _explorer_operation_label(self, spec):
        label = f"{spec['operation']} {spec['model']}"
        return f"{label}.{spec['method']}" if spec["method"] else label

    @api.model
    def _explorer_applied_answer(self, spec, outcome, log):
        if spec["targets"]:
            summary = _(
                "Done: %(operation)s on %(records)s records of %(model)s "
                "(%(changed)s changed, %(created)s created). Change log %(log)s."
            ) % {
                "operation": spec["operation"],
                "records": len(spec["targets"]),
                "model": spec["targets"]._name,
                "changed": outcome["changed"],
                "created": sum(outcome["created"].values()),
                "log": log.id,
            }
        else:
            summary = _(
                "Done: %(created)s records created (%(detail)s). Change log %(log)s."
            ) % {
                "created": sum(outcome["created"].values()),
                "detail": self._explorer_counts_text(outcome["created"]),
                "log": log.id,
            }
        warnings = []
        if not outcome["undo"].get("possible"):
            warnings.append(
                _("This change cannot be undone: %s.") % outcome["undo"].get("reason")
            )
        result = {
            "operation": spec["operation"],
            "model": spec["model"],
            "mode": spec["mode"],
            "records": len(spec["targets"]),
            "created": outcome["created"],
            "other_changes": outcome["other_changes"],
            "deleted": outcome["deleted"],
            "effects": outcome["effects"],
            "returned": outcome["returned"],
            "log_id": log.id,
            "undoable": bool(outcome["undo"].get("possible")),
        }
        return {"summary": summary, "warnings": warnings, "result": result}

    # explorer_write

    @guarded_tool(
        input_schema=WRITE_INPUTS,
        output_schema=WRITE_OUTPUT,
        required_inputs=["operation", "model", "purpose"],
        write=True,
        apply="_explorer_write_apply",
        simulate=True,
        timeout_ms=WRITE_TIMEOUT_MS,
        log_result=False,
    )
    def _ai_explorer_write(self, operation, model, purpose, **kwargs):
        payload = json.dumps(
            dict(kwargs, operation=operation, model=model), default=str
        )
        label = f"{operation} {model}"
        with self._explorer_logged("write", label, purpose, payload) as log:
            log.update(
                state="preview", model_name=model, mode=kwargs.get("mode") or "normal"
            )
            self._explorer_write_check_access()
            self._explorer_check_rate("write")
            spec = self._explorer_write_spec(operation, model, **kwargs)
            log.update(
                operation=self._explorer_operation_label(spec),
                fingerprint=self._explorer_write_fingerprint(spec),
                relations=model,
                record_ids=",".join(map(str, spec["targets"].ids)),
                row_count=len(spec["targets"]),
            )
            if spec["unsimulated"]:
                answer = self._explorer_unsimulated_preview(spec)
            else:
                answer = self._explorer_write_simulate(spec)
            log["effects"] = json.dumps(answer["result"]["effects"], default=str)
            return answer

    @api.model
    def _explorer_write_apply(self, plan, operation, model, purpose, **kwargs):
        payload = json.dumps(
            dict(kwargs, operation=operation, model=model), default=str
        )
        start = time.monotonic()
        try:
            self._explorer_write_check_access()
            spec = self._explorer_write_spec(
                operation, model, target_ids=plan["target_ids"], **kwargs
            )
            outcome = self._explorer_write_execute(spec)
        except Exception as error:
            self._explorer_log_failure(
                "write",
                f"{operation} {model}",
                purpose,
                payload,
                error,
                start,
                model,
                kwargs.get("mode"),
            )
            raise
        log = self._explorer_write_log(
            spec, purpose, payload, outcome, int((time.monotonic() - start) * 1000)
        )
        return self._explorer_applied_answer(spec, outcome, log)

    @api.model
    def _explorer_log_failure(
        self, tool, operation, purpose, payload, error, start, model, mode
    ):
        self.env["pms.ai.explorer.log"]._explorer_record(
            {
                "tool": tool,
                "operation": operation,
                "purpose": purpose,
                "payload": payload,
                "state": "failed",
                "model_name": model,
                "mode": mode or "normal",
                "error": str(error.args[0] if error.args else error) or repr(error),
                "duration_ms": int((time.monotonic() - start) * 1000),
            }
        )

    # explorer_undo

    @api.model
    def _explorer_undo_entry(self, log_id):
        entry = self.env["pms.ai.explorer.log"].sudo().browse(log_id).exists()
        if not entry or entry.tool != "write":
            raise UserError(
                _("There is no change of explorer_write with id %s.") % log_id
            )
        if entry.user_id != self.env.user and not self.env.user.has_group(GROUP_ADMIN):
            raise AccessError(_("You can only undo your own changes."))
        if entry.state == "undone":
            raise UserError(_("The change %s was already undone.") % log_id)
        if entry.state != "applied":
            raise UserError(_("Only applied changes can be undone."))
        undo = json.loads(entry.changes or "{}").get("undo") or {}
        if not undo.get("possible"):
            raise UserError(
                _("The change %(log)s cannot be undone: %(reason)s.")
                % {"log": log_id, "reason": undo.get("reason") or "-"}
            )
        return entry, undo

    @api.model
    def _explorer_undo_spec(self, log_id, mode, target_ids=None):
        entry, undo = self._explorer_undo_entry(log_id)
        model = self._explorer_check_model_name(entry.model_name)
        spec = {
            "model": entry.model_name,
            "method": None,
            "args": [],
            "kwargs": {},
            "context": {},
            "mode": mode or "normal",
            "domain": [],
        }
        if undo["kind"] == "archive_created":
            records = self._explorer_resolve_ids(
                model, target_ids if target_ids is not None else undo["ids"]
            )
            active = records.filtered(model._active_name)
            if not active:
                raise UserError(_("What the change created is already archived."))
            spec.update(operation="archive", targets=active, values={})
            return entry, spec
        stored = undo["records"]
        ids = [int(record_id) for record_id in stored]
        records = self._explorer_resolve_ids(model, ids)
        names = sorted({name for values in stored.values() for name in values})
        current = self._explorer_snapshot(records, names)
        conflicts = []
        restore = {}
        for record_id, values in stored.items():
            now = current.get(int(record_id), {})
            for name, (_old, new) in values.items():
                if now.get(name) != new:
                    conflicts.append(f"{model._name} {record_id} {name}")
            restore[record_id] = {
                name: [(6, 0, old or [])]
                if model._fields[name].type == "many2many"
                else old
                for name, (old, _new) in values.items()
                if old != _new
            }
        if conflicts:
            raise UserError(
                _(
                    "The change cannot be undone: these values changed after it: "
                    "%s. Nothing was changed."
                )
                % ", ".join(conflicts[:20])
            )
        restore = {key: values for key, values in restore.items() if values}
        if not restore:
            raise UserError(_("The change left nothing to put back."))
        spec.update(
            operation="restore",
            targets=records.browse([int(key) for key in restore]),
            values=restore,
        )
        return entry, spec

    @guarded_tool(
        input_schema={
            "log_id": {
                "type": "integer",
                "minimum": 1,
                "description": "log_id returned by the confirmed explorer_write.",
            },
            "mode": WRITE_INPUTS["mode"],
            "purpose": PURPOSE_SCHEMA,
        },
        output_schema=WRITE_OUTPUT,
        required_inputs=["log_id", "purpose"],
        write=True,
        apply="_explorer_undo_apply",
        simulate=True,
        timeout_ms=WRITE_TIMEOUT_MS,
        log_result=False,
    )
    def _ai_explorer_undo(self, log_id, purpose, mode="normal"):
        payload = json.dumps({"log_id": log_id, "mode": mode})
        with self._explorer_logged("undo", f"undo {log_id}", purpose, payload) as log:
            log.update(state="preview", mode=mode)
            self._explorer_write_check_access()
            self._explorer_check_rate("undo")
            entry, spec = self._explorer_undo_spec(log_id, mode)
            log.update(
                operation=f"undo {log_id}: {self._explorer_operation_label(spec)}",
                model_name=spec["model"],
                record_ids=",".join(map(str, spec["targets"].ids)),
                row_count=len(spec["targets"]),
            )
            answer = self._explorer_write_simulate(spec)
            answer["result"]["undoes"] = entry.id
            log["effects"] = json.dumps(answer["result"]["effects"], default=str)
            return answer

    @api.model
    def _explorer_undo_apply(self, plan, log_id, purpose, mode="normal"):
        payload = json.dumps({"log_id": log_id, "mode": mode})
        start = time.monotonic()
        try:
            self._explorer_write_check_access()
            entry, spec = self._explorer_undo_spec(log_id, mode, plan["target_ids"])
            outcome = self._explorer_write_execute(spec)
        except Exception as error:
            self._explorer_log_failure(
                "undo", f"undo {log_id}", purpose, payload, error, start, None, mode
            )
            raise
        log = self._explorer_write_log(
            spec,
            purpose,
            payload,
            outcome,
            int((time.monotonic() - start) * 1000),
            undo_of=entry,
        )
        entry.write({"state": "undone"})
        answer = self._explorer_applied_answer(spec, outcome, log)
        answer["result"]["undoable"] = False
        answer["result"]["undoes"] = entry.id
        return answer
