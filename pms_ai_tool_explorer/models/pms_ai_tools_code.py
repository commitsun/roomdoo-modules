import inspect
import json
import os
import re
import time

import odoo
from odoo import _, api, models
from odoo.exceptions import UserError
from odoo.modules.module import get_module_path

from odoo.addons.pms_ai_tool.tools import guarded_tool

from ..explorer import fingerprint, redact_lines, truncate_text
from .pms_ai_tools_explorer import GROUP_READ, PURPOSE_SCHEMA

CODE_EXTENSIONS = frozenset(
    {".py", ".xml", ".csv", ".js", ".rst", ".md", ".txt", ".sql"}
)
ASSET_DIRS = frozenset({"static", "i18n", "i18n_extra"})
SKIP_DIRS = frozenset({"__pycache__", ".git", "node_modules"})
MAX_HITS = 50
DEFAULT_HITS = 30
MAX_READ_LINES = 400
DEFAULT_READ_LINES = 200
MAX_METHOD_LINES = 150
SEARCH_SECONDS = 10
LINE_CHARS = 240
IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
MODULE_NAME = re.compile(r"^[A-Za-z0-9_]+$")
MODEL_NAME = re.compile(r"^[a-z0-9_.]+$")


def _numbered(first, lines):
    return "\n".join(f"{first + index}: {line}" for index, line in enumerate(lines))


class PmsAiTools(models.AbstractModel):
    _inherit = "pms.ai.tools"

    @api.model
    def _explorer_installed(self):
        self.env.cr.execute(
            "SELECT name FROM ir_module_module WHERE state = 'installed'"
        )
        return sorted(row[0] for row in self.env.cr.fetchall())

    @api.model
    def _explorer_module_root(self, module):
        """Real path of an installed module, or an error for anything else."""
        if not module or not MODULE_NAME.match(module):
            raise UserError(_("Give the technical name of an installed module."))
        if module not in self._explorer_installed():
            raise UserError(_("The module %s is not installed.") % module)
        path = get_module_path(module, display_warning=False)
        if not path:
            raise UserError(_("The code of the module %s is not found.") % module)
        return os.path.realpath(path)

    @api.model
    def _explorer_model_modules(self, model):
        if not model or not MODEL_NAME.match(model) or model not in self.env:
            raise UserError(_("There is no model %s.") % model)
        modules = []
        for klass in type(self.env[model]).__mro__:
            module = getattr(klass, "_module", None)
            if (
                module
                and getattr(klass, "_name", None) == model
                and module not in modules
            ):
                modules.append(module)
        return modules

    @api.model
    def _explorer_inside(self, root, path):
        return os.path.commonpath([root, os.path.realpath(path)]) == root

    @api.model
    def _explorer_code_files(self, modules, include_assets):
        """Code files of ``modules``: (module, module root, path)."""
        for module in modules:
            path = get_module_path(module, display_warning=False)
            if not path:
                continue
            root = os.path.realpath(path)
            for directory, dirnames, filenames in os.walk(root):
                dirnames[:] = sorted(
                    name
                    for name in dirnames
                    if name not in SKIP_DIRS
                    and (include_assets or directory != root or name not in ASSET_DIRS)
                )
                for filename in sorted(filenames):
                    if os.path.splitext(filename)[1].lower() in CODE_EXTENSIONS:
                        yield module, root, os.path.join(directory, filename)

    @api.model
    def _explorer_code_search(self, values):  # noqa: C901
        pattern = values.get("pattern") or ""
        if not pattern.strip():
            raise UserError(_("Give the text to search for."))
        flags = re.IGNORECASE if values.get("ignore_case") else 0
        try:
            regex = re.compile(
                pattern if values.get("regex") else re.escape(pattern), flags
            )
        except re.error as error:
            raise UserError(
                _("The regular expression is not valid: %s") % error
            ) from None
        if values.get("module"):
            self._explorer_module_root(values["module"])
            modules = [values["module"]]
        elif values.get("model"):
            modules = self._explorer_model_modules(values["model"])
        else:
            modules = self._explorer_installed()
        max_hits = min(values.get("max_hits") or DEFAULT_HITS, MAX_HITS)
        hits = []
        scanned = 0
        stopped = None
        deadline = time.monotonic() + SEARCH_SECONDS
        for module, root, path in self._explorer_code_files(
            modules, values.get("include_assets")
        ):
            if time.monotonic() > deadline:
                stopped = "time"
                break
            if not self._explorer_inside(root, path):
                continue
            try:
                with open(path, encoding="utf-8", errors="replace") as handle:
                    text = handle.read()
            except OSError:
                continue
            scanned += 1
            if not regex.search(text):
                continue
            lines = text.splitlines()
            for number, line in enumerate(lines, 1):
                if not regex.search(line):
                    continue
                first = max(number - 1, 1)
                around = [
                    truncate_text(item, LINE_CHARS)
                    for item in lines[first - 1 : number + 1]
                ]
                hits.append(
                    {
                        "module": module,
                        "path": os.path.relpath(path, root),
                        "line": number,
                        "lines": _numbered(first, redact_lines(around)),
                    }
                )
                if len(hits) >= max_hits:
                    stopped = "hits"
                    break
            if stopped:
                break
        warnings = []
        if stopped == "hits":
            warnings.append(
                _("Stopped at %s matches: narrow the search to a module or a model.")
                % max_hits
            )
        elif stopped == "time":
            warnings.append(
                _("Stopped after %s seconds: narrow the search to a module or a model.")
                % SEARCH_SECONDS
            )
        return {
            "summary": _("%(hits)s matches in %(files)s files.")
            % {"hits": len(hits), "files": scanned},
            "warnings": warnings,
            "result": {
                "matches": hits,
                "files_scanned": scanned,
                "modules": len(modules),
            },
        }

    @api.model
    def _explorer_code_read(self, values):
        module = values.get("module")
        root = self._explorer_module_root(module)
        relative = (values.get("path") or "").strip()
        if not relative or os.path.isabs(relative) or "\x00" in relative:
            raise UserError(
                _("Give a path inside the module, such as models/res_partner.py.")
            )
        path = os.path.realpath(os.path.join(root, relative))
        if not self._explorer_inside(root, path):
            raise UserError(_("The path must stay inside the module."))
        parts = os.path.relpath(path, root).split(os.sep)
        if any(part in SKIP_DIRS for part in parts):
            raise UserError(_("That folder cannot be read."))
        if parts[0] in ASSET_DIRS and not values.get("include_assets"):
            raise UserError(
                _(
                    "Files of static/ and i18n/ are left out unless include_assets "
                    "is true."
                )
            )
        if os.path.splitext(path)[1].lower() not in CODE_EXTENSIONS:
            raise UserError(
                _("Only code files can be read: %s.")
                % ", ".join(sorted(CODE_EXTENSIONS))
            )
        if not os.path.isfile(path):
            raise UserError(
                _("There is no file %(path)s in %(module)s.")
                % {"path": relative, "module": module}
            )
        with open(path, encoding="utf-8", errors="replace") as handle:
            lines = handle.read().splitlines()
        first = max(values.get("from_line") or 1, 1)
        last = values.get("to_line") or first + DEFAULT_READ_LINES - 1
        last = min(last, first + MAX_READ_LINES - 1, len(lines))
        if first > len(lines):
            raise UserError(_("The file has only %s lines.") % len(lines))
        shown = [truncate_text(line, 400) for line in lines[first - 1 : last]]
        warnings = []
        if last < len(lines):
            warnings.append(
                _("The file goes on until line %(total)s: ask for from_line %(next)s.")
                % {"total": len(lines), "next": last + 1}
            )
        return {
            "summary": _("%(path)s of %(module)s, lines %(first)s to %(last)s.")
            % {"path": relative, "module": module, "first": first, "last": last},
            "warnings": warnings,
            "result": {
                "module": module,
                "path": os.path.relpath(path, root),
                "from_line": first,
                "to_line": last,
                "total_lines": len(lines),
                "code": _numbered(first, redact_lines(shown)),
            },
        }

    @api.model
    def _explorer_source_path(self, module, path):
        if not path:
            return None
        if module:
            root = get_module_path(module, display_warning=False)
            if root and self._explorer_inside(os.path.realpath(root), path):
                return os.path.relpath(os.path.realpath(path), os.path.realpath(root))
        odoo_root = os.path.dirname(os.path.realpath(odoo.__file__))
        if self._explorer_inside(odoo_root, path):
            return "odoo/" + os.path.relpath(os.path.realpath(path), odoo_root)
        return os.path.basename(path)

    @api.model
    def _explorer_code_method(self, values):
        model = values.get("model")
        method = values.get("method") or ""
        if not model or not MODEL_NAME.match(model) or model not in self.env:
            raise UserError(_("There is no model %s.") % model)
        if not IDENTIFIER.match(method):
            raise UserError(_("Give the name of a method, such as action_confirm."))
        chain = []
        for klass in type(self.env[model]).__mro__:
            function = vars(klass).get(method)
            if function is None:
                continue
            if isinstance(function, staticmethod | classmethod):
                function = function.__func__
            elif isinstance(function, property):
                function = function.fget
            if not callable(function):
                continue
            function = inspect.unwrap(function)
            module = getattr(klass, "_module", None)
            try:
                source, first = inspect.getsourcelines(function)
                path = inspect.getsourcefile(function)
            except (OSError, TypeError):
                source, first, path = [], 0, None
            lines = redact_lines([line.rstrip("\n") for line in source])
            chain.append(
                {
                    "module": module or "odoo (core)",
                    "path": self._explorer_source_path(module, path),
                    "line": first,
                    "code": _numbered(first, lines[:MAX_METHOD_LINES]),
                    "truncated": len(lines) > MAX_METHOD_LINES,
                }
            )
        if not chain:
            raise UserError(
                _("The model %(model)s has no method %(method)s.")
                % {"model": model, "method": method}
            )
        return {
            "summary": _(
                "%(method)s of %(model)s is defined %(count)s times; the first one "
                "runs first and each super() goes to the next one."
            )
            % {"method": method, "model": model, "count": len(chain)},
            "result": {"model": model, "method": method, "chain": chain},
        }

    @guarded_tool(
        input_schema={
            "operation": {
                "type": "string",
                "enum": ["search", "read", "method"],
                "description": "search: find a text in the code of the installed "
                "modules. read: lines of a file of a module. method: every "
                "definition of a method of a model in this installation, in the "
                "order they run.",
            },
            "pattern": {
                "type": "string",
                "maxLength": 200,
                "description": "search: the text to find (a regular expression if "
                "regex is true).",
            },
            "module": {
                "type": "string",
                "maxLength": 100,
                "description": "read: the module of the file. search: look only in "
                "this module.",
            },
            "model": {
                "type": "string",
                "maxLength": 128,
                "description": "method: the model. search: look only in the modules "
                "that define or extend this model.",
            },
            "path": {
                "type": "string",
                "maxLength": 300,
                "description": "read: path of the file inside the module.",
            },
            "method": {
                "type": "string",
                "maxLength": 100,
                "description": "method: the name of the method.",
            },
            "from_line": {"type": "integer", "minimum": 1},
            "to_line": {"type": "integer", "minimum": 1},
            "regex": {"type": "boolean"},
            "ignore_case": {"type": "boolean"},
            "include_assets": {
                "type": "boolean",
                "description": "Also look in static/ and i18n/.",
            },
            "max_hits": {"type": "integer", "minimum": 1, "maximum": MAX_HITS},
            "purpose": PURPOSE_SCHEMA,
        },
        output_schema={
            "matches": {"type": "array", "items": {"type": "object"}},
            "code": {"type": "string"},
            "chain": {"type": "array", "items": {"type": "object"}},
        },
        required_inputs=["operation", "purpose"],
    )
    def _ai_explorer_code(self, operation, purpose, **values):
        payload = json.dumps(values, ensure_ascii=False, default=str)
        with self._explorer_logged("code", operation, purpose, payload) as log:
            self._explorer_check_group(GROUP_READ)
            self._explorer_check_rate("code")
            log["fingerprint"] = fingerprint(
                "code",
                operation,
                values.get("module"),
                values.get("model"),
                values.get("path"),
                values.get("method"),
                values.get("pattern"),
            )
            handlers = {
                "search": self._explorer_code_search,
                "read": self._explorer_code_read,
                "method": self._explorer_code_method,
            }
            answer = handlers[operation](values)
            result = answer["result"]
            log["relations"] = ", ".join(
                filter(
                    None,
                    [result.get("module"), result.get("model"), result.get("path")],
                )
            )
            log["row_count"] = len(
                result.get("matches") or result.get("chain") or []
            ) or (
                result.get("to_line", 0) - result.get("from_line", 0) + 1
                if "to_line" in result
                else 0
            )
            return answer
