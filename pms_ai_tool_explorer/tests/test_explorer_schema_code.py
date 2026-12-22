from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import ExplorerCase

PURPOSE = "¿Dónde se guarda esto?"


# After every module is installed: the permissions cover all the models.
@tagged("post_install", "-at_install")
class TestExplorerSchemaCode(ExplorerCase):
    def _schema(self, operation, user=None, **kwargs):
        return self._run(
            "schema",
            user or self.reader,
            operation=operation,
            purpose=PURPOSE,
            **kwargs,
        )

    def _code(self, operation, user=None, **kwargs):
        return self._run(
            "code", user or self.reader, operation=operation, purpose=PURPOSE, **kwargs
        )

    # Schema

    def test_search(self):
        result = self._schema("search", term="country")["result"]
        self.assertIn("res_country", [row["table"] for row in result["tables"]])
        self.assertTrue(result["columns"])
        with self.assertRaises(UserError):
            self._schema("search", term="x")

    def test_table(self):
        result = self._schema("table", name="res_users")["result"]
        columns = {row["column"]: row for row in result["columns"]}
        self.assertEqual(result["models"], ["res.users"])
        self.assertNotIn("readable", columns["login"])
        self.assertFalse(columns["password"]["readable"])
        self.assertEqual(columns["partner_id"]["references"], "res_partner")
        self.assertEqual(
            self._schema("table", name="res.users")["result"]["table"], "res_users"
        )
        filtered = self._schema("table", name="res_users", term="login")["result"]
        self.assertIn("login", [row["column"] for row in filtered["columns"]])
        self.assertNotIn("password", [row["column"] for row in filtered["columns"]])
        for name in ("res_users; drop", "no_such_table", "no.such.model"):
            with self.subTest(name=name), self.assertRaises(UserError):
                self._schema("table", name=name)

    def test_model(self):
        result = self._schema("model", name="res.partner", term="name")["result"]
        names = {field["name"]: field for field in result["fields"]}
        self.assertIn("base", names["name"]["modules"])
        self.assertIn("base", result["modules"])
        full = self._schema("model", name="res.partner")["result"]
        self.assertIn(
            "action_archive", [method["name"] for method in full["action_methods"]]
        )
        self.assertEqual(full["table"], "res_partner")

    def test_modules(self):
        result = self._schema("modules", term="pms_ai_tool")["result"]
        self.assertIn(
            "pms_ai_tool_explorer", [row["name"] for row in result["modules"]]
        )
        grouped = self._schema("modules")["result"]
        self.assertTrue(grouped["repositories"])

    # Code

    def test_code_search_and_read(self):
        result = self._code(
            "search", pattern="EXPLORER_INSTRUCTIONS =", module="pms_ai_tool_explorer"
        )["result"]
        self.assertEqual(result["matches"][0]["path"], "models/mcp_server.py")
        read = self._code(
            "read",
            module="pms_ai_tool_explorer",
            path="models/mcp_server.py",
            from_line=1,
            to_line=3,
        )["result"]
        self.assertTrue(read["code"].startswith("1: "))
        self.assertEqual(read["to_line"], 3)

    def test_code_stays_in_installed_modules(self):
        for values in (
            {"module": "pms_ai_tool_explorer", "path": "../pms_ai_tool/tools.py"},
            {"module": "pms_ai_tool_explorer", "path": "/etc/passwd"},
            {"module": "pms_ai_tool_explorer", "path": "static/description/index.html"},
            {"module": "pms_ai_tool_explorer", "path": "__manifest__.pyc"},
            {"module": "no_such_module", "path": "__init__.py"},
            {"module": "../etc", "path": "passwd"},
        ):
            with self.subTest(values=values), self.assertRaises(UserError):
                self._code("read", **values)

    def test_code_method_chain(self):
        result = self._code("method", model="res.partner", method="write")["result"]
        modules = [entry["module"] for entry in result["chain"]]
        self.assertIn("base", modules)
        self.assertEqual(modules[-1], "odoo (core)")
        with self.assertRaises(UserError):
            self._code("method", model="res.partner", method="no_such_method")

    def test_only_the_team(self):
        with self.assertRaises(AccessError):
            self._schema("search", user=self.outsider, term="country")
        with self.assertRaises(AccessError):
            self._code("search", user=self.outsider, pattern="def write")
