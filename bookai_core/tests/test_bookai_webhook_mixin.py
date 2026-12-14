import json
from unittest.mock import patch

import requests

from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import TestBookaiCommon

WEBHOOK_LOGGER = "odoo.addons.bookai_core.models.bookai_webhook_mixin"
WEBHOOK_PATH = f"{WEBHOOK_LOGGER}.requests.post"


@tagged("post_install", "-at_install")
class TestBookaiWebhookMixin(TestBookaiCommon):
    def test_get_bookai_config_returns_params(self):
        base_url, token = self.agent._get_bookai_config()
        self.assertEqual(base_url, "https://bookai.test")
        self.assertEqual(token, "test-token-123")

    def test_get_bookai_config_empty_when_not_set(self):
        self.icp.set_param("pms_bookai.api_endpoint", "")
        self.icp.set_param("pms_bookai.api_token", "")
        base_url, token = self.agent._get_bookai_config()
        self.assertEqual(base_url, "")
        self.assertEqual(token, "")

    def test_notify_webhook_skipped_without_config(self):
        self.icp.set_param("pms_bookai.api_endpoint", "")
        self.icp.set_param("pms_bookai.api_token", "")
        # Earlier changes of the test leave first: count only this block.
        self.env["bookai.webhook.mixin"]._bookai_flush_webhooks()
        with patch("requests.post") as mock_post:
            self.agent._notify_bookai_webhook("upsert")
            self.env["bookai.webhook.mixin"]._bookai_flush_webhooks()
        mock_post.assert_not_called()

    def test_notify_webhook_posts_payload(self):
        # Earlier changes of the test leave first: count only this block.
        self.env["bookai.webhook.mixin"]._bookai_flush_webhooks()
        with patch(WEBHOOK_PATH) as mock_post:
            self.agent._notify_bookai_webhook("upsert")
            self.env["bookai.webhook.mixin"]._bookai_flush_webhooks()
        mock_post.assert_called_once()
        call_kwargs = mock_post.call_args
        self.assertIn("/webhooks/agent-updated", call_kwargs[0][0])

    def test_notify_webhook_delete_sends_action_delete(self):
        data = [{"agent_id": 99, "technical_name": "deleted"}]
        # Earlier changes of the test leave first: count only this block.
        self.env["bookai.webhook.mixin"]._bookai_flush_webhooks()
        with patch(WEBHOOK_PATH) as mock_post:
            self.agent._notify_bookai_webhook_delete(data)
            self.env["bookai.webhook.mixin"]._bookai_flush_webhooks()
        mock_post.assert_called_once()
        payload = json.loads(mock_post.call_args[1]["data"])
        self.assertEqual(payload["action"], "delete")
        self.assertEqual(payload["type"], "agent_updated")

    @mute_logger(WEBHOOK_LOGGER)
    def test_post_webhook_catches_connection_error(self):
        with patch(
            WEBHOOK_PATH,
            side_effect=requests.exceptions.ConnectionError,
        ):
            # Should not raise
            self.agent._bookai_post_webhook(
                "https://bookai.test/webhooks/test",
                {"Authorization": "Bearer x"},
                {"test": True},
            )

    @mute_logger(WEBHOOK_LOGGER)
    def test_post_webhook_catches_timeout(self):
        with patch(
            WEBHOOK_PATH,
            side_effect=requests.exceptions.Timeout,
        ):
            self.agent._bookai_post_webhook(
                "https://bookai.test/webhooks/test",
                {"Authorization": "Bearer x"},
                {"test": True},
            )

    def test_webhook_skip_fields_suppresses_write(self):
        server = self.env["bookai.mcp.server"].create(
            {
                "name": "Test MCP",
                "transport_type": "stdio",
                "command": "echo",
            }
        )
        # Earlier changes of the test leave first: count only this block.
        self.env["bookai.webhook.mixin"]._bookai_flush_webhooks()
        with patch(WEBHOOK_PATH) as mock_post:
            server.write({"connection_status": "connected"})
            self.env["bookai.webhook.mixin"]._bookai_flush_webhooks()
        mock_post.assert_not_called()

    def test_webhook_non_skip_fields_triggers_write(self):
        server = self.env["bookai.mcp.server"].create(
            {
                "name": "Test MCP",
                "transport_type": "stdio",
                "command": "echo",
            }
        )
        # Earlier changes of the test leave first: count only this block.
        self.env["bookai.webhook.mixin"]._bookai_flush_webhooks()
        with patch(WEBHOOK_PATH) as mock_post:
            server.write({"name": "Renamed MCP"})
            self.env["bookai.webhook.mixin"]._bookai_flush_webhooks()
        self.assertTrue(mock_post.called)

    # --- sent after the commit -------------------------------------------------

    def test_webhook_waits_for_the_commit(self):
        """The backend reads Odoo again on a webhook: it must not see old data."""
        self.env["bookai.webhook.mixin"]._bookai_flush_webhooks()
        with patch(WEBHOOK_PATH) as mock_post:
            self.site.write({"name": "Before the commit"})
            mock_post.assert_not_called()
            self.env["bookai.webhook.mixin"]._bookai_flush_webhooks()
        mock_post.assert_called_once()

    def test_webhook_dropped_when_rolled_back(self):
        self.env["bookai.webhook.mixin"]._bookai_flush_webhooks()
        with patch(WEBHOOK_PATH) as mock_post:
            self.site.write({"name": "Never committed"})
            # What a rollback does with the postcommit queue.
            self.env.cr.postcommit.clear()
            self.env["bookai.webhook.mixin"]._bookai_flush_webhooks()
        mock_post.assert_not_called()

    def test_webhook_once_per_record_with_its_last_payload(self):
        self.env["bookai.webhook.mixin"]._bookai_flush_webhooks()
        with patch(WEBHOOK_PATH) as mock_post:
            self.site.write({"name": "First"})
            self.site.write({"name": "Second"})
            self.env["bookai.webhook.mixin"]._bookai_flush_webhooks()
        mock_post.assert_called_once()
        payload = json.loads(mock_post.call_args.kwargs["data"])
        self.assertEqual(payload["property_data"]["name"], "Second")

    def test_webhooks_of_different_records_all_leave(self):
        other = self.env["bookai.site"].create({"name": "Other", "code": "other-site"})
        self.env["bookai.webhook.mixin"]._bookai_flush_webhooks()
        with patch(WEBHOOK_PATH) as mock_post:
            (self.site | other).write({"tz": "Europe/Lisbon"})
            self.env["bookai.webhook.mixin"]._bookai_flush_webhooks()
        sent = [
            json.loads(call.kwargs["data"])["property_id"]
            for call in mock_post.call_args_list
        ]
        self.assertCountEqual(sent, [self.site.id, other.id])
