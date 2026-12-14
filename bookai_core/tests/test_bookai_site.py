import json
from unittest.mock import patch

from psycopg2 import IntegrityError

from odoo.exceptions import ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import TestBookaiCommon


@tagged("post_install", "-at_install")
class TestBookaiSite(TestBookaiCommon):
    def test_defaults(self):
        site = self.env["bookai.site"].create({"name": "Roomdoo", "code": "roomdoo"})
        self.assertEqual(site.bookai_mode, "disabled")
        self.assertTrue(site.active)
        self.assertTrue(site.tz)

    def test_display_name_has_code(self):
        self.assertEqual(self.site.display_name, "[test-site] Test Site")

    @mute_logger("odoo.sql_db")
    def test_code_unique(self):
        with self.assertRaises(IntegrityError), self.cr.savepoint():
            self.env["bookai.site"].create({"name": "Other", "code": "test-site"})

    def test_code_without_spaces(self):
        with self.assertRaises(ValidationError):
            self.env["bookai.site"].create({"name": "Spaces", "code": " spaces "})

    def test_fields_kept_for_the_sdk(self):
        """The backend's SDK reads these fields by their PMS names."""
        expected = {
            "bookai.agent": "property_scope_ids",
            "bookai.kb.document": "pms_property_ids",
            "bookai.execution": "pms_property_id",
            "bookai.agent.audit.log": "pms_property_id",
            "bookai.agent.usage": "pms_property_id",
        }
        for model, field_name in expected.items():
            field = self.env[model]._fields[field_name]
            self.assertEqual(field.comodel_name, "bookai.site", model)

    def test_scopes_point_to_sites(self):
        self.agent.property_scope_ids = self.site
        self.kb_doc.pms_property_ids = self.site
        execution = self.env["bookai.execution"].create(
            {"agent_id": self.agent.id, "pms_property_id": self.site.id}
        )
        self.assertEqual(execution.pms_property_id, self.site)
        self.assertEqual(self.agent.property_scope_ids, self.site)
        self.assertEqual(self.kb_doc.pms_property_ids, self.site)

    def test_wa_phone_lists_its_sites(self):
        account = self.env["bookai.wa.account"].create(
            {"name": "WABA", "waba_id": "waba-1"}
        )
        phone = self.env["bookai.wa.phone"].create(
            {
                "wa_account_id": account.id,
                "phone_number_id": "pn-1",
                "display_number": "+34 600 000 000",
            }
        )
        self.site.wa_phone_id = phone
        self.assertEqual(phone.property_ids, self.site)
        self.assertEqual(phone.name, "pn-1 (+34 600 000 000)")

    def test_usage_without_site(self):
        """Runs of a host have no hotel: usage does not require a site."""
        usage = self.env["bookai.agent.usage"].create(
            {
                "agent_id": self.agent.id,
                "llm_account_id": self.llm_account.id,
                "tokens_in": 10,
                "tokens_out": 5,
            }
        )
        self.assertFalse(usage.pms_property_id)


WEBHOOK_PATH = "odoo.addons.bookai_core.models.bookai_webhook_mixin.requests.post"


@tagged("post_install", "-at_install")
class TestBookaiSiteWebhook(TestBookaiCommon):
    def sent(self, mock_post):
        return [json.loads(call.kwargs["data"]) for call in mock_post.call_args_list]

    def test_new_site_is_sent_as_a_property(self):
        # Earlier changes of the test leave first: count only this block.
        self.env["bookai.webhook.mixin"]._bookai_flush_webhooks()
        with patch(WEBHOOK_PATH) as mock_post:
            site = self.env["bookai.site"].create(
                {"name": "Roomdoo", "code": "roomdoo", "bookai_mode": "ai"}
            )
            self.env["bookai.webhook.mixin"]._bookai_flush_webhooks()
        [payload] = self.sent(mock_post)
        self.assertTrue(
            mock_post.call_args.args[0].endswith("/webhooks/property-updated")
        )
        self.assertEqual(payload["type"], "property_updated")
        self.assertEqual(payload["property_id"], site.id)
        data = payload["property_data"]
        self.assertEqual(data["id"], site.id)
        self.assertEqual(data["name"], "Roomdoo")
        self.assertEqual(data["external_code"], "roomdoo")
        self.assertEqual(data["bookai_mode"], "ai")
        self.assertIsNone(data["bookai_wa_phone_number_id"])

    def test_whatsapp_number_travels_with_the_site(self):
        account = self.env["bookai.wa.account"].create(
            {
                "name": "Team",
                "waba_id": "waba-team",
                "access_token": "meta-token",
                "verify_token": "verify",
            }
        )
        phone = self.env["bookai.wa.phone"].create(
            {
                "wa_account_id": account.id,
                "phone_number_id": "pn-team",
                "display_number": "+34 900 000 000",
            }
        )
        # Earlier changes of the test leave first: count only this block.
        self.env["bookai.webhook.mixin"]._bookai_flush_webhooks()
        with patch(WEBHOOK_PATH) as mock_post:
            self.site.wa_phone_id = phone
            self.env["bookai.webhook.mixin"]._bookai_flush_webhooks()
        data = self.sent(mock_post)[0]["property_data"]
        self.assertEqual(data["bookai_wa_phone_number_id"], "pn-team")
        self.assertEqual(data["bookai_wa_display_number"], "+34 900 000 000")
        self.assertEqual(data["bookai_wa_account_id"], "waba-team")
        self.assertEqual(data["bookai_wa_access_token"], "meta-token")
        self.assertEqual(data["bookai_wa_verify_token"], "verify")

    def test_only_watched_fields_are_sent(self):
        # Earlier changes of the test leave first: count only this block.
        self.env["bookai.webhook.mixin"]._bookai_flush_webhooks()
        with patch(WEBHOOK_PATH) as mock_post:
            self.site.active = False
            self.env["bookai.webhook.mixin"]._bookai_flush_webhooks()
        mock_post.assert_not_called()
