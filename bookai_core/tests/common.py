from unittest.mock import patch

from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestBookaiCommon(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        # Stub the BooKAI webhook HTTP call for the whole test class. Most
        # tests create or write bookai records, which fire a fire-and-forget
        # webhook to the configured endpoint. Tests that assert webhook
        # behaviour re-patch the same target locally.
        webhook_patcher = patch(
            "odoo.addons.bookai_core.models.bookai_webhook_mixin.requests.post"
        )
        cls.webhook_post_mock = webhook_patcher.start()
        cls.addClassCleanup(webhook_patcher.stop)

        # BooKAI config
        cls.icp = cls.env["ir.config_parameter"].sudo()
        cls.icp.set_param("pms_bookai.api_endpoint", "https://bookai.test")
        cls.icp.set_param("pms_bookai.api_token", "test-token-123")

        cls.site = cls.env["bookai.site"].create(
            {"name": "Test Site", "code": "test-site"}
        )

        # LLM Account
        cls.llm_account = cls.env["bookai.llm.account"].create(
            {
                "name": "Test LLM",
                "provider": "openai",
                "api_key": "sk-test",
                "default_model": "gpt-4",
            }
        )

        # Agent
        cls.agent = cls.env["bookai.agent"].create(
            {
                "name": "Test Agent",
                "technical_name": "test-agent",
                "description": "Test agent",
                "system_prompt": "You are a test agent.",
                "caller_type": "internal",
                "identity_mode": "technical_user",
                "technical_user_id": cls.env.user.id,
                "llm_account_id": cls.llm_account.id,
            }
        )

        # Tool
        cls.tool_sdk = cls.env["bookai.tool"].create(
            {
                "name": "test.tool",
                "description": "A test tool",
                "tool_type": "sdk",
                "sdk_method": "test.method",
            }
        )

        # KB Document
        cls.kb_doc = cls.env["bookai.kb.document"].create(
            {
                "name": "Test KB",
                "source_type": "markdown",
                "content": "# Test content",
            }
        )
