import inspect
import json
import os
import re
from collections import defaultdict

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.modules.module import get_module_path
from odoo.osv import expression
from odoo.tools import escape_psql

from odoo.addons.pms_ai_tool.tools import guarded_tool

from ..explorer import fingerprint, truncate_text
from .pms_ai_tools_explorer import GROUP_READ, PURPOSE_SCHEMA

MAX_SEARCH_TABLES = 30
MAX_SEARCH_COLUMNS = 60
MAX_FIELDS = 150
MAX_METHODS = 120
MAX_MODULES = 60
MAX_SELECTION = 20
MAX_GLOSSARY = 15
HELP_CHARS = 160
ACTION_METHOD = re.compile(r"^(action|button)_\w+$")
TABLE_NAME = re.compile(r"^[a-z0-9_]+$")
MODEL_NAME = re.compile(r"^[a-z0-9_.]+$")


def repository_of(path):
    """Name of the repository that holds a module directory."""
    parts = os.path.realpath(path).split(os.sep)
    if "src" in parts and parts.index("src") + 1 < len(parts):
        return parts[parts.index("src") + 1]
    return parts[-2] if len(parts) > 1 else path


class PmsAiTools(models.AbstractModel):
    _inherit = "pms.ai.tools"

    # Helpers

    @api.model
    def _explorer_label(self, value):
        """A translatable value of the database, in the language of the user."""
        if isinstance(value, dict):
            return (
                value.get(self.env.lang)
                or value.get("en_US")
                or next(iter(value.values()), "")
            )
        return value or ""

    @api.model
    def _explorer_models_by_table(self):
        """``{table: [models]}`` and ``{m2m table: [(model, field)]}``."""
        tables = defaultdict(list)
        many2many = defaultdict(list)
        for name, model in self.env.registry.models.items():
            if model._abstract or model._transient:
                continue
            tables[model._table].append(name)
            for field in model._fields.values():
                if field.type == "many2many" and field.store and field.relation:
                    many2many[field.relation].append((name, field.name))
        return tables, many2many

    @api.model
    def _explorer_glossary(self, sources):
        """Terms of the PMS glossary about these models or fields, if installed."""
        if "pms.ai.glossary.term" not in self.env or not sources:
            return []
        domain = expression.OR(
            [[("source", "=ilike", escape_psql(source) + "%")] for source in sources]
        )
        terms = (
            self.env["pms.ai.glossary.term"].sudo().search(domain, limit=MAX_GLOSSARY)
        )
        return [{"code": term.code, "name": term.name} for term in terms]

    @api.model
    def _explorer_role_warning(self):
        grants = self.env["pms.ai.explorer.grants"]
        if grants._explorer_role_exists():
            return []
        return [
            _(
                "The database user of the explorer does not exist yet: explorer_sql "
                "cannot read anything."
            )
        ]

    # Operations

    @api.model
    def _explorer_schema_search(self, name, term):
        term = (term or name or "").strip()
        if len(term) < 2:
            raise UserError(_("Give a word of at least 2 letters to search for."))
        unaccent = expression.get_unaccent_wrapper(self.env.cr)
        pattern = f"%{escape_psql(term)}%"
        tables, _many2many = self._explorer_models_by_table()
        models_by_name = {
            model: table for table, names in tables.items() for model in names
        }
        granted = self.env["pms.ai.explorer.grants"]._explorer_granted_columns(
            self.env["pms.ai.explorer.grants"]._explorer_role()
        )
        self.env.cr.execute(
            f"""
            SELECT m.model, m.name
              FROM ir_model m
             WHERE {unaccent("m.model")} ILIKE {unaccent("%(pattern)s")}
                OR {unaccent("m.name::text")} ILIKE {unaccent("%(pattern)s")}
             ORDER BY m.model
            """,
            {"pattern": pattern},
        )
        found_tables = [
            {
                "table": models_by_name[model],
                "model": model,
                "label": self._explorer_label(label),
                "readable": bool(granted.get(models_by_name[model])),
            }
            for model, label in self.env.cr.fetchall()
            if model in models_by_name
        ]
        self.env.cr.execute(
            f"""
            SELECT f.model, f.name, f.ttype, f.field_description, f.relation
              FROM ir_model_fields f
             WHERE f.store
               AND ({unaccent("f.name")} ILIKE {unaccent("%(pattern)s")}
                    OR {unaccent("f.field_description::text")}
                       ILIKE {unaccent("%(pattern)s")})
             ORDER BY f.model, f.name
            """,
            {"pattern": pattern},
        )
        found_columns = [
            {
                "table": models_by_name[model],
                "column": column,
                "model": model,
                "label": self._explorer_label(label),
                "field_type": field_type,
                "relation": relation or None,
                "readable": column in granted.get(models_by_name[model], ()),
            }
            for model, column, field_type, label, relation in self.env.cr.fetchall()
            if model in models_by_name
        ]
        warnings = self._explorer_role_warning()
        if (
            len(found_tables) > MAX_SEARCH_TABLES
            or len(found_columns) > MAX_SEARCH_COLUMNS
        ):
            warnings.append(
                _("There are more matches than shown: search for a longer word.")
            )
        return {
            "summary": _("%(tables)s tables and %(columns)s columns match %(term)s.")
            % {
                "tables": len(found_tables),
                "columns": len(found_columns),
                "term": term,
            },
            "warnings": warnings,
            "result": {
                "tables": found_tables[:MAX_SEARCH_TABLES],
                "columns": found_columns[:MAX_SEARCH_COLUMNS],
            },
        }

    @api.model
    def _explorer_resolve_table(self, name):
        """The table of a table or model name, and the models stored in it."""
        tables, many2many = self._explorer_models_by_table()
        if "." in name:
            if not MODEL_NAME.match(name) or name not in self.env:
                raise UserError(_("There is no model %s.") % name)
            model = self.env[name]
            if model._abstract or model._transient:
                raise UserError(
                    _("The model %s has no table: it is not stored.") % name
                )
            return model._table, tables.get(model._table, [name]), many2many
        if not TABLE_NAME.match(name):
            raise UserError(_("There is no table %s.") % name)
        if name not in tables and name not in many2many:
            raise UserError(
                _("There is no table %s of an installed model: search for a word.")
                % name
            )
        return name, tables.get(name, []), many2many

    @api.model
    def _explorer_schema_table(self, name, term):  # noqa: C901
        if not name:
            raise UserError(
                _("Give the table (res_partner) or the model (res.partner).")
            )
        table, models_, many2many = self._explorer_resolve_table(name.strip())
        cr = self.env.cr
        cr.execute(
            """
            SELECT c.oid, c.reltuples::bigint, c.relkind
              FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE n.nspname = 'public' AND c.relname = %s
            """,
            [table],
        )
        row = cr.fetchone()
        if not row:
            raise UserError(_("The table %s does not exist in the database.") % table)
        oid, estimate, kind = row
        cr.execute(
            """
            SELECT a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull
              FROM pg_attribute a
             WHERE a.attrelid = %s AND a.attnum > 0 AND NOT a.attisdropped
             ORDER BY a.attnum
            """,
            [oid],
        )
        columns = cr.fetchall()
        cr.execute(
            """
            SELECT a.attname, target.relname
              FROM pg_constraint con
              JOIN pg_attribute a
                ON a.attrelid = con.conrelid AND a.attnum = con.conkey[1]
              JOIN pg_class target ON target.oid = con.confrelid
             WHERE con.conrelid = %s AND con.contype = 'f'
            """,
            [oid],
        )
        foreign_keys = dict(cr.fetchall())
        fields_info = {}
        selections = defaultdict(list)
        if models_:
            cr.execute(
                """
                SELECT f.name, f.ttype, f.field_description, f.help, f.relation, f.id
                  FROM ir_model_fields f
                 WHERE f.model = ANY(%s) AND f.store
                """,
                [models_],
            )
            fields_info = {row[0]: row for row in cr.fetchall()}
            selection_ids = [
                info[5] for info in fields_info.values() if info[1] == "selection"
            ]
            if selection_ids:
                cr.execute(
                    """
                    SELECT field_id, value, name
                      FROM ir_model_fields_selection
                     WHERE field_id = ANY(%s)
                     ORDER BY field_id, sequence, id
                    """,
                    [selection_ids],
                )
                for field_id, value, label in cr.fetchall():
                    selections[field_id].append(
                        f"{value}: {self._explorer_label(label)}"
                    )
        grants = self.env["pms.ai.explorer.grants"]
        readable = grants._explorer_granted_columns(grants._explorer_role()).get(
            table, set()
        )
        extra_tables, extra_columns = grants._explorer_extra_exclusions()
        table_reason = grants._explorer_table_reason(table, extra_tables)
        reason_labels = dict(
            self.env["pms.ai.explorer.exclusion"]
            ._fields["reason"]
            ._description_selection(self.env)
        )
        needle = (term or "").strip().lower()
        rows = []
        for column, sql_type, not_null in columns:
            info = fields_info.get(column)
            label = self._explorer_label(info[2]) if info else ""
            if needle and needle not in column.lower() and needle not in label.lower():
                continue
            entry = {"column": column, "type": sql_type}
            if not_null:
                entry["required"] = True
            if info:
                entry.update(field_type=info[1], label=label)
                if info[4]:
                    entry["relation"] = info[4]
                help_text = self._explorer_label(info[3])
                if help_text:
                    entry["help"] = truncate_text(
                        " ".join(help_text.split()), HELP_CHARS
                    )
                if info[1] == "selection" and selections.get(info[5]):
                    entry["selection"] = selections[info[5]][:MAX_SELECTION]
            if column in foreign_keys:
                entry["references"] = foreign_keys[column]
            reason = table_reason or grants._explorer_column_reason(
                table, column, extra_columns
            )
            if column not in readable:
                entry["readable"] = False
                if reason:
                    entry["hidden"] = reason_labels.get(reason, reason)
            rows.append(entry)
        related_tables = sorted(
            {
                relation
                for relation, pairs in many2many.items()
                if any(model in models_ for model, _field in pairs)
            }
        )
        warnings = self._explorer_role_warning()
        if not models_:
            warnings.append(
                _("This is the table of a many2many field: %s.")
                % ", ".join(f"{model}.{field}" for model, field in many2many[table])
            )
        return {
            "summary": _("Table %(table)s: %(columns)s columns, about %(rows)s rows.")
            % {"table": table, "columns": len(rows), "rows": max(estimate, 0)},
            "warnings": warnings,
            "result": {
                "table": table,
                "models": models_,
                "kind": {"v": "view", "m": "materialized view"}.get(kind, "table"),
                "estimated_rows": max(estimate, 0),
                "columns": rows,
                "many2many_tables": related_tables,
                "glossary": self._explorer_glossary(models_),
            },
        }

    @api.model
    def _explorer_field_modules(self, model):
        self.env.cr.execute(
            """
            SELECT f.name, array_agg(DISTINCT d.module ORDER BY d.module)
              FROM ir_model_fields f
              JOIN ir_model_data d ON d.model = 'ir.model.fields' AND d.res_id = f.id
             WHERE f.model = %s
             GROUP BY f.name
            """,
            [model],
        )
        return dict(self.env.cr.fetchall())

    @api.model
    def _explorer_method_owners(self, cls, name):
        owners = []
        for klass in cls.__mro__:
            module = getattr(klass, "_module", None)
            if name in vars(klass) and module and module not in owners:
                owners.append(module)
        return owners or ["odoo (core)"]

    @api.model
    def _explorer_field_entry(self, field, modules):
        entry = {
            "name": field.name,
            "type": field.type,
            "label": field.string,
            "stored": bool(field.store),
        }
        if field.comodel_name:
            entry["relation"] = field.comodel_name
        if field.compute:
            entry["compute"] = field.compute if isinstance(field.compute, str) else True
        if field.related:
            entry["related"] = ".".join(field.related)
        for flag in ("required", "readonly", "company_dependent"):
            if getattr(field, flag, False):
                entry[flag] = True
        if field.translate:
            entry["translate"] = True
        if field.groups:
            entry["groups"] = field.groups
        if field.type == "selection":
            try:
                values = field._description_selection(self.env)
            except Exception:
                values = []
            if isinstance(values, list):
                entry["selection"] = [
                    f"{value}: {label}" for value, label in values[:MAX_SELECTION]
                ]
        if modules:
            entry["modules"] = modules
        return entry

    @api.model
    def _explorer_schema_model(self, name, term):
        name = (name or "").strip()
        if not MODEL_NAME.match(name) or name not in self.env:
            raise UserError(_("There is no model %s.") % name)
        model = self.env[name]
        cls = type(model)
        field_modules = self._explorer_field_modules(name)
        needle = (term or "").strip().lower()
        fields_ = [
            self._explorer_field_entry(field, field_modules.get(field_name))
            for field_name, field in sorted(
                model._fields.items(), key=lambda item: (not item[1].store, item[0])
            )
            if not needle
            or needle in field_name.lower()
            or needle in (field.string or "").lower()
        ]
        methods = []
        for method_name in sorted(dir(cls)):
            if not ACTION_METHOD.match(method_name):
                continue
            function = getattr(cls, method_name, None)
            if not callable(function):
                continue
            if needle and needle not in method_name.lower():
                continue
            doc = inspect.getdoc(function) or ""
            methods.append(
                {
                    "name": method_name,
                    "modules": self._explorer_method_owners(cls, method_name),
                    "doc": truncate_text(doc.strip().splitlines()[0], HELP_CHARS)
                    if doc.strip()
                    else "",
                }
            )
        model_modules = []
        for klass in reversed(cls.__mro__):
            module = getattr(klass, "_module", None)
            if (
                module
                and getattr(klass, "_name", None) == name
                and module not in model_modules
            ):
                model_modules.append(module)
        warnings = []
        if len(fields_) > MAX_FIELDS:
            warnings.append(
                _("The model has %s fields: give term to filter them.") % len(fields_)
            )
        if len(methods) > MAX_METHODS:
            warnings.append(
                _("Only the first %s action methods are shown.") % MAX_METHODS
            )
        return {
            "summary": _("Model %(model)s (%(label)s): %(fields)s fields.")
            % {"model": name, "label": model._description, "fields": len(fields_)},
            "warnings": warnings,
            "result": {
                "model": name,
                "label": model._description,
                "table": None if model._abstract else model._table,
                "kind": "abstract"
                if model._abstract
                else "transient"
                if model._transient
                else "stored",
                "modules": model_modules,
                "inherits": dict(model._inherits),
                "rec_name": model._rec_name,
                "order": model._order,
                "fields": fields_[:MAX_FIELDS],
                "sql_constraints": [
                    {"name": constraint[0], "definition": constraint[1]}
                    for constraint in model._sql_constraints
                ],
                "python_constraints": [
                    {
                        "method": method.__name__,
                        "fields": list(method._constrains)
                        if not callable(method._constrains)
                        else "dynamic",
                    }
                    for method in model._constraint_methods
                ],
                "action_methods": methods[:MAX_METHODS],
                "glossary": self._explorer_glossary([name]),
            },
        }

    @api.model
    def _explorer_schema_modules(self, name, term):
        term = (term or name or "").strip()
        modules = (
            self.env["ir.module.module"]
            .sudo()
            .search(
                [("state", "=", "installed")]
                + (
                    [
                        "|",
                        "|",
                        ("name", "ilike", term),
                        ("shortdesc", "ilike", term),
                        ("summary", "ilike", term),
                    ]
                    if term
                    else []
                ),
                order="name",
            )
        )
        paths = {
            module.name: get_module_path(module.name, display_warning=False) or ""
            for module in modules
        }
        if not term:
            by_repository = defaultdict(list)
            for module in modules:
                by_repository[repository_of(paths[module.name])].append(module.name)
            return {
                "summary": _("%s installed modules.") % len(modules),
                "result": {
                    "repositories": [
                        {
                            "repository": repository,
                            "count": len(names),
                            "modules": names,
                        }
                        for repository, names in sorted(by_repository.items())
                    ]
                },
            }
        rows = [
            {
                "name": module.name,
                "title": module.shortdesc,
                "version": module.latest_version,
                "summary": module.summary or "",
                "repository": repository_of(paths[module.name]),
                "depends": module.dependencies_id.mapped("name"),
                "updated": module.write_date
                and fields.Datetime.context_timestamp(
                    self, module.write_date
                ).isoformat(timespec="minutes"),
            }
            for module in modules[:MAX_MODULES]
        ]
        warnings = []
        if len(modules) > MAX_MODULES:
            warnings.append(_("Only the first %s modules are shown.") % MAX_MODULES)
        return {
            "summary": _("%(count)s installed modules match %(term)s.")
            % {"count": len(modules), "term": term},
            "warnings": warnings,
            "result": {"modules": rows},
        }

    # The tool

    @guarded_tool(
        input_schema={
            "operation": {
                "type": "string",
                "enum": ["search", "table", "model", "modules"],
                "description": "search: tables and columns by a word of their "
                "name or label. table: the columns of a table, their meaning and "
                "which ones explorer_sql can read. model: an Odoo model, its "
                "fields, the modules that define it and the action methods. "
                "modules: the installed modules.",
            },
            "name": {
                "type": "string",
                "maxLength": 128,
                "description": "table and model: a table (res_partner) or a model "
                "(res.partner).",
            },
            "term": {
                "type": "string",
                "maxLength": 100,
                "description": "search: the word to look for. table, model and "
                "modules: a word to filter the columns, fields or modules.",
            },
            "purpose": PURPOSE_SCHEMA,
        },
        output_schema={
            "tables": {"type": "array", "items": {"type": "object"}},
            "columns": {"type": "array", "items": {"type": "object"}},
            "fields": {"type": "array", "items": {"type": "object"}},
            "action_methods": {"type": "array", "items": {"type": "object"}},
            "modules": {"type": "array"},
            "repositories": {"type": "array", "items": {"type": "object"}},
        },
        required_inputs=["operation", "purpose"],
    )
    def _ai_explorer_schema(self, operation, purpose, name=None, term=None):
        payload = json.dumps({"name": name, "term": term}, ensure_ascii=False)
        with self._explorer_logged("schema", operation, purpose, payload) as log:
            self._explorer_check_group(GROUP_READ)
            self._explorer_check_rate("schema")
            log["fingerprint"] = fingerprint("schema", operation, name, term)
            handlers = {
                "search": self._explorer_schema_search,
                "table": self._explorer_schema_table,
                "model": self._explorer_schema_model,
                "modules": self._explorer_schema_modules,
            }
            answer = handlers[operation](name, term)
            result = answer["result"]
            log["relations"] = ", ".join(
                filter(None, [result.get("table"), result.get("model")])
            ) or (name or term or "")
            log["row_count"] = len(
                result.get("columns")
                or result.get("fields")
                or result.get("modules")
                or result.get("repositories")
                or []
            )
            return answer
