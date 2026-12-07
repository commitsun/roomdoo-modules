from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import tagged

from ..models.mcp_server import EXPLORER_INSTRUCTIONS
from ..models.pms_ai_explorer_log import EXPORT_MARKER
from .common import ExplorerCase


# After every module is installed: the permissions cover all the models.
@tagged("post_install", "-at_install")
class TestExplorerUsage(ExplorerCase):
    def _log(self, user, payload, purpose, fingerprint, tool="sql"):
        return self.env["pms.ai.explorer.log"].create(
            {
                "user_id": user.id,
                "tool": tool,
                "operation": "select",
                "payload": payload,
                "purpose": purpose,
                "fingerprint": fingerprint,
                "relations": "pms_folio",
                "duration_ms": 10,
            }
        )

    def test_patterns(self):
        self._log(self.reader, "SELECT 1 FROM pms_folio WHERE id = 1", "Folio 1", "aaa")
        self._log(self.admin, "SELECT 1 FROM pms_folio WHERE id = 2", "Folio 2", "aaa")
        self._log(self.reader, "SELECT 2", "Otra cosa", "bbb")
        answer = self._run("usage", self.admin, purpose="¿Qué piden?", tool="sql")
        patterns = {row["fingerprint"]: row for row in answer["result"]["patterns"]}
        first = patterns["aaa"]
        self.assertEqual(answer["result"]["patterns"][0]["fingerprint"], "aaa")
        self.assertEqual(first["calls"], 2)
        self.assertEqual(
            sorted(first["people"]), sorted([self.reader.login, self.admin.login])
        )
        self.assertEqual(sorted(first["purposes"]), ["Folio 1", "Folio 2"])
        self.assertEqual(answer["result"]["calls_by_person"][self.reader.login], 2)

    def test_only_administrators(self):
        with self.assertRaises(AccessError):
            self._run("usage", self.reader, purpose="¿Qué piden?")

    def test_purge(self):
        old = self._log(self.reader, "SELECT 1", "Antigua", "ccc")
        recent = self._log(self.reader, "SELECT 2", "Reciente", "ddd")
        attachment = self.env["ir.attachment"].create(
            {"name": "old.csv", "raw": b"a", "description": EXPORT_MARKER}
        )
        long_ago = fields.Datetime.now() - timedelta(days=400)
        self.env.cr.execute(
            "UPDATE pms_ai_explorer_log SET create_date = %s WHERE id = %s",
            [long_ago, old.id],
        )
        self.env.cr.execute(
            "UPDATE ir_attachment SET create_date = %s WHERE id = %s",
            [long_ago, attachment.id],
        )
        self.env.invalidate_all()
        self.env["pms.ai.explorer.log"]._cron_purge()
        self.assertFalse(old.exists())
        self.assertTrue(recent.exists())
        self.assertFalse(attachment.exists())

    def test_instructions(self):
        server = self.env["mcp.server"].create(
            {"name": "Explorer", "tool_ids": [(6, 0, self.tools["sql"].ids)]}
        )
        other = self.env["mcp.server"].create(
            {
                "name": "Other",
                "tool_ids": [(6, 0, self.env.ref("ai_tool.current_date").ids)],
            }
        )
        self.assertIn(EXPLORER_INSTRUCTIONS.strip(), server._get_instructions())
        self.assertNotIn("explorer_sql", other._get_instructions() or "")
        if "instructions" in server._fields:
            server.instructions = "Notes of the person."
            text = server._get_instructions()
            self.assertTrue(text.startswith("Notes of the person."))
            self.assertIn("explorer_sql", text)
