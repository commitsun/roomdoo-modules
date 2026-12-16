from unittest.mock import MagicMock, patch

from psycopg2 import IntegrityError

from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import TestBookaiCommon


@tagged("post_install", "-at_install")
class TestBookaiTool(TestBookaiCommon):
    @mute_logger("odoo.sql_db")
    def test_name_type_unique_constraint(self):
        self.env["bookai.tool"].create(
            {
                "name": "dup.tool",
                "description": "First",
                "tool_type": "sdk",
            }
        )
        with self.assertRaises(IntegrityError), self.cr.savepoint():
            self.env["bookai.tool"].create(
                {
                    "name": "dup.tool",
                    "description": "Second",
                    "tool_type": "sdk",
                }
            )

    def test_name_type_unique_different_type_ok(self):
        self.env["bookai.tool"].create(
            {
                "name": "multi.tool",
                "description": "SDK",
                "tool_type": "sdk",
            }
        )
        tool2 = self.env["bookai.tool"].create(
            {
                "name": "multi.tool",
                "description": "MCP",
                "tool_type": "mcp",
            }
        )
        self.assertTrue(tool2.id)

    def _mcp_tool(self, server, name="whoami"):
        return self.env["bookai.tool"].create(
            {
                "name": name,
                "description": "From an MCP server",
                "tool_type": "mcp",
                "mcp_server_id": server.id,
                "mcp_tool_name": name,
            }
        )

    def _mcp_server(self, name):
        return self.env["bookai.mcp.server"].create(
            {
                "name": name,
                "transport_type": "http",
                "url": "https://mcp.example.com/mcp",
            }
        )

    def test_mcp_tool_name_repeats_across_servers(self):
        """One entry of the same server per agent: same tool names in each."""
        first = self._mcp_tool(self._mcp_server("Connector · support"))
        second = self._mcp_tool(self._mcp_server("Connector · monitor"))
        self.assertEqual(first.name, second.name)
        self.assertNotEqual(first.mcp_server_id, second.mcp_server_id)

    @mute_logger("odoo.sql_db")
    def test_mcp_tool_name_unique_within_a_server(self):
        server = self._mcp_server("Connector · support")
        self._mcp_tool(server)
        with self.assertRaises(IntegrityError), self.cr.savepoint():
            self._mcp_tool(server)

    def test_deleting_a_server_takes_its_tools_and_their_bindings(self):
        """A tool without its server would be looked up by name, that is,
        through the entry of another agent."""
        gone = self._mcp_server("Connector · support")
        kept = self._mcp_server("Connector · monitor")
        tool_gone = self._mcp_tool(gone)
        tool_kept = self._mcp_tool(kept)
        archived = self._mcp_tool(gone, name="old_tool")
        archived.active = False
        binding = self.env["bookai.agent.tool.binding"].create(
            {"agent_id": self.agent.id, "tool_id": tool_gone.id}
        )

        gone.unlink()

        self.assertFalse((tool_gone | archived).exists())
        self.assertFalse(binding.exists())
        self.assertTrue(tool_kept.exists())
        self.assertEqual(tool_kept.mcp_server_id, kept)

    def test_compute_agent_count(self):
        self.env["bookai.agent.tool.binding"].create(
            {"agent_id": self.agent.id, "tool_id": self.tool_sdk.id}
        )
        self.tool_sdk.invalidate_recordset()
        self.assertEqual(self.tool_sdk.agent_count, 1)

    def test_sync_sdk_tools_creates_new(self):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "tools": [
                {
                    "name": "synced.tool",
                    "description": "From API",
                    "input_schema": {"type": "object"},
                    "sdk_method": "synced.method",
                }
            ]
        }
        mock_resp.raise_for_status = MagicMock()
        with patch("requests.get", return_value=mock_resp):
            self.env["bookai.tool"].action_sync_sdk_tools()
        tool = self.env["bookai.tool"].search(
            [("name", "=", "synced.tool"), ("tool_type", "=", "sdk")]
        )
        self.assertTrue(tool)
        self.assertEqual(tool.description, "From API")

    def test_sync_sdk_tools_updates_existing(self):
        tool = self.env["bookai.tool"].create(
            {
                "name": "update.tool",
                "description": "Old desc",
                "tool_type": "sdk",
                "sdk_method": "old.method",
            }
        )
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "tools": [
                {
                    "name": "update.tool",
                    "description": "New desc",
                    "input_schema": {},
                    "sdk_method": "new.method",
                }
            ]
        }
        mock_resp.raise_for_status = MagicMock()
        with patch("requests.get", return_value=mock_resp):
            self.env["bookai.tool"].action_sync_sdk_tools()
        tool.invalidate_recordset()
        self.assertEqual(tool.description, "New desc")

    def test_sync_sdk_tools_archives_stale(self):
        tool = self.env["bookai.tool"].create(
            {
                "name": "stale.tool",
                "description": "Will be archived",
                "tool_type": "sdk",
            }
        )
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"tools": []}
        mock_resp.raise_for_status = MagicMock()
        with patch("requests.get", return_value=mock_resp):
            self.env["bookai.tool"].action_sync_sdk_tools()
        tool.invalidate_recordset()
        self.assertFalse(tool.active)

    def test_sync_sdk_tools_skips_without_config(self):
        self.icp.set_param("pms_bookai.api_endpoint", "")
        self.icp.set_param("pms_bookai.api_token", "")
        with patch("requests.get") as mock_get:
            self.env["bookai.tool"].action_sync_sdk_tools()
        mock_get.assert_not_called()
