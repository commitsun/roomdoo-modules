import json
import socket
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from odoo.addons.pms_ai_tool.tools import PARAM_WRITE_ENABLED

from ..models.mcp_server import EXPLORER_WRITE_INSTRUCTIONS
from ..models.pms_ai_tools_write import PARAM_MAX_RECORDS, _plain, model_denied
from ..watch import CursorEndBlocked, NetworkBlocked, current_watch, watching
from .common import ExplorerCase


@tagged("post_install", "-at_install")
class TestExplorerWrite(ExplorerCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["ir.config_parameter"].sudo().set_param(PARAM_WRITE_ENABLED, "True")
        for name in ("write", "undo"):
            cls.tools[name].sudo().write(
                {
                    "write_enabled": True,
                    "allowed_user_ids": [(6, 0, (cls.writer | cls.reader).ids)],
                }
            )
        cls.partner = cls.env["res.partner"].create(
            {"name": "Explorer Old Name", "email": "old@example.com"}
        )

    def _write(self, user=None, confirm_with=None, **kwargs):
        kwargs.setdefault("purpose", "Test change")
        if confirm_with:
            kwargs.update(
                confirm=True,
                confirmation_token=confirm_with["confirmation"]["confirmation_token"],
            )
        return self._run("write", user or self.writer, **kwargs)

    def _write_and_confirm(self, user=None, **kwargs):
        preview = self._write(user=user, **kwargs)
        return preview, self._write(user=user, confirm_with=preview, **kwargs)

    def _undo(self, log_id, user=None, confirm_with=None, **kwargs):
        kwargs.update(log_id=log_id, purpose=kwargs.get("purpose", "Undo it"))
        if confirm_with:
            kwargs.update(
                confirm=True,
                confirmation_token=confirm_with["confirmation"]["confirmation_token"],
            )
        return self._run("undo", user or self.writer, **kwargs)

    def _fresh(self, record):
        record.invalidate_recordset()
        return record

    def test_preview_changes_nothing_and_confirm_applies(self):
        args = {
            "operation": "write",
            "model": "res.partner",
            "record_ids": [self.partner.id],
            "values_json": json.dumps({"name": "Explorer New Name"}),
        }
        preview = self._write(**args)
        self.assertEqual(self._fresh(self.partner).name, "Explorer Old Name")
        change = preview["result"]["changes"][0]
        fields_changed = {item["field"]: item for item in change["fields"]}
        self.assertEqual(fields_changed["name"]["before"], "Explorer Old Name")
        self.assertEqual(fields_changed["name"]["after"], "Explorer New Name")
        self.assertTrue(preview["confirmation"]["confirmation_token"])
        applied = self._write(confirm_with=preview, **args)
        self.assertEqual(self._fresh(self.partner).name, "Explorer New Name")
        log = self.env["pms.ai.explorer.log"].browse(applied["result"]["log_id"])
        self.assertEqual(log.state, "applied")
        self.assertEqual(log.user_id, self.writer)
        self.assertTrue(applied["result"]["undoable"])
        # The chatter of the partner shows the person as the author.
        self.assertEqual(self.partner.write_uid, self.writer)

    def test_token_bound_to_the_data(self):
        args = {
            "operation": "write",
            "model": "res.partner",
            "record_ids": [self.partner.id],
            "values_json": json.dumps({"email": "new@example.com"}),
        }
        preview = self._write(**args)
        self.partner.write({"email": "meanwhile@example.com"})
        with self.assertRaises(UserError):
            self._write(confirm_with=preview, **args)
        self.assertEqual(self._fresh(self.partner).email, "meanwhile@example.com")

    def test_undo_restores_values(self):
        _preview, applied = self._write_and_confirm(
            operation="write",
            model="res.partner",
            record_ids=[self.partner.id],
            values_json=json.dumps({"name": "Explorer Wrong Name"}),
        )
        log_id = applied["result"]["log_id"]
        preview = self._undo(log_id)
        self.assertEqual(self._fresh(self.partner).name, "Explorer Wrong Name")
        self._undo(log_id, confirm_with=preview)
        self.assertEqual(self._fresh(self.partner).name, "Explorer Old Name")
        log = self.env["pms.ai.explorer.log"].browse(log_id)
        self.assertEqual(log.state, "undone")
        with self.assertRaises(UserError):
            self._undo(log_id)

    def test_undo_refuses_after_a_later_change(self):
        _preview, applied = self._write_and_confirm(
            operation="write",
            model="res.partner",
            record_ids=[self.partner.id],
            values_json=json.dumps({"name": "Explorer Second Name"}),
        )
        self.partner.write({"name": "Explorer Third Name"})
        with self.assertRaisesRegex(UserError, "changed after"):
            self._undo(applied["result"]["log_id"])
        self.assertEqual(self._fresh(self.partner).name, "Explorer Third Name")

    def test_undo_only_own_changes(self):
        _preview, applied = self._write_and_confirm(
            operation="write",
            model="res.partner",
            record_ids=[self.partner.id],
            values_json=json.dumps({"comment": "Mine"}),
        )
        self.reader.sudo().write(
            {
                "groups_id": [
                    (4, self.env.ref("pms_ai_tool_explorer.group_explorer_write").id)
                ]
            }
        )
        with self.assertRaises(AccessError):
            self._undo(applied["result"]["log_id"], user=self.reader)

    def test_create_and_undo_archives(self):
        args = {
            "operation": "create",
            "model": "res.partner",
            "values_json": json.dumps({"name": "Explorer Created Partner"}),
        }
        preview = self._write(**args)
        self.assertEqual(preview["result"]["created"].get("res.partner"), 1)
        self.assertEqual(
            preview["result"]["created_values"][0]["fields"]["name"],
            "Explorer Created Partner",
        )
        self.assertFalse(
            self.env["res.partner"].search([("name", "=", "Explorer Created Partner")])
        )
        applied = self._write(confirm_with=preview, **args)
        created = self.env["res.partner"].search(
            [("name", "=", "Explorer Created Partner")]
        )
        self.assertEqual(len(created), 1)
        log_id = applied["result"]["log_id"]
        undo = self._undo(log_id)
        self._undo(log_id, confirm_with=undo)
        self.assertFalse(self._fresh(created).active)

    def test_archive_and_call(self):
        _preview, applied = self._write_and_confirm(
            operation="archive", model="res.partner", record_ids=[self.partner.id]
        )
        self.assertFalse(self._fresh(self.partner).active)
        undo = self._undo(applied["result"]["log_id"])
        self._undo(applied["result"]["log_id"], confirm_with=undo)
        self.assertTrue(self._fresh(self.partner).active)
        _preview, applied = self._write_and_confirm(
            operation="call",
            model="res.partner",
            method="action_archive",
            record_ids=[self.partner.id],
        )
        self.assertFalse(self._fresh(self.partner).active)
        self.assertFalse(applied["result"]["undoable"])

    def test_refused_models_and_methods(self):
        cases = [
            {
                "operation": "write",
                "model": "res.users",
                "record_ids": [self.writer.id],
            },
            {
                "operation": "write",
                "model": "ir.config_parameter",
                "record_ids": [1],
            },
            {"operation": "write", "model": "mail.message", "record_ids": [1]},
            {
                "operation": "call",
                "model": "res.partner",
                "method": "unlink",
                "record_ids": [self.partner.id],
            },
            {
                "operation": "call",
                "model": "res.partner",
                "method": "_compute_display_name",
                "record_ids": [self.partner.id],
            },
            {
                "operation": "call",
                "model": "res.partner",
                "method": "toggle_active",
                "record_ids": [self.partner.id],
            },
        ]
        for args in cases:
            args.setdefault("values_json", json.dumps({"name": "X"}))
            if args["operation"] == "call":
                args.pop("values_json")
            with self.subTest(args=args), self.assertRaises(AccessError):
                self._write(**args)
        self.assertTrue(self._fresh(self.partner).active)

    def test_vetoes_reach_relations(self):
        # The partner itself can be changed, its users cannot.
        for commands in ([[0, 0, {"login": "explorer-new", "name": "X"}]], [[4, 1]]):
            with self.subTest(commands=commands), self.assertRaises(AccessError):
                self._write(
                    operation="write",
                    model="res.partner",
                    record_ids=[self.partner.id],
                    values_json=json.dumps({"user_ids": commands}),
                )

    def test_refused_requests(self):
        child = self.env["res.partner"].create(
            {"name": "Explorer Child", "parent_id": self.partner.id}
        )
        category = self.env["res.partner.category"].create({"name": "Explorer Tag"})
        cases = [
            # Commands that delete.
            {"values_json": json.dumps({"child_ids": [[2, child.id]]})},
            {"values_json": json.dumps({"child_ids": [[3, child.id]]})},
            {"values_json": json.dumps({"child_ids": [[5]]})},
            {"values_json": json.dumps({"category_id": [[2, category.id]]})},
            # Unknown and magic fields.
            {"values_json": json.dumps({"no_such_field": 1})},
            {"values_json": json.dumps({"write_uid": 1})},
            # Context keys that are not accepted.
            {
                "values_json": json.dumps({"name": "X"}),
                "context_json": json.dumps({"tracking_disable": True}),
            },
            # Records and domain at once, or neither.
            {
                "values_json": json.dumps({"name": "X"}),
                "domain_json": json.dumps([["id", "=", self.partner.id]]),
            },
        ]
        for extra in cases:
            args = {
                "operation": "write",
                "model": "res.partner",
                "record_ids": [self.partner.id],
            }
            args.update(extra)
            with self.subTest(extra=extra), self.assertRaises(UserError):
                self._write(**args)
        self.assertTrue(child.exists())

    def test_record_limit(self):
        self.env["ir.config_parameter"].sudo().set_param(PARAM_MAX_RECORDS, "2")
        partners = self.env["res.partner"].create(
            [{"name": f"Explorer Limit {index}"} for index in range(3)]
        )
        with self.assertRaisesRegex(UserError, "At most 2"):
            self._write(
                operation="archive", model="res.partner", record_ids=partners.ids
            )
        with self.assertRaisesRegex(UserError, "more than 2"):
            self._write(
                operation="archive",
                model="res.partner",
                domain_json=json.dumps([["name", "like", "Explorer Limit"]]),
            )

    def test_needs_the_write_group(self):
        # In the allowed users of the tool, but without the group.
        with self.assertRaises(AccessError):
            self._write(
                user=self.reader,
                operation="write",
                model="res.partner",
                record_ids=[self.partner.id],
                values_json=json.dumps({"name": "X"}),
            )
        # Not even in the allowed users.
        with self.assertRaises(AccessError):
            self._write(
                user=self.outsider,
                operation="write",
                model="res.partner",
                record_ids=[self.partner.id],
                values_json=json.dumps({"name": "X"}),
            )

    def test_automations_are_noted_not_run_in_the_preview(self):
        self.env["base.automation"].create(
            {
                "name": "Explorer test automation",
                "model_id": self.env.ref("base.model_res_partner").id,
                "trigger": "on_write",
                "state": "code",
                "code": "record.write({'comment': 'automated'})",
                "filter_domain": "[('name', '=', 'Explorer Automated')]",
            }
        )
        args = {
            "operation": "write",
            "model": "res.partner",
            "record_ids": [self.partner.id],
            "values_json": json.dumps({"name": "Explorer Automated"}),
        }
        preview = self._write(**args)
        automations = preview["result"]["effects"]["automations"]
        self.assertEqual(automations[0]["automation"], "Explorer test automation")
        changed = {item["field"] for item in preview["result"]["changes"][0]["fields"]}
        self.assertNotIn("comment", changed)
        # Silent: the automation does not run when confirmed either.
        silent = dict(args, mode="silent")
        preview = self._write(**silent)
        self._write(confirm_with=preview, **silent)
        self.assertFalse(self._fresh(self.partner).comment)
        # Normal: it runs.
        self.partner.write({"name": "Explorer Old Name"})
        self._write_and_confirm(**args)
        self.assertIn("automated", self._fresh(self.partner).comment)

    def test_notification_rules_are_noted_not_run(self):
        folio_model = type(self.env["pms.folio"])
        rule = self.env["pms.property.notification.rule"].browse()
        with (
            patch.object(
                folio_model,
                "_pms_notification_should_skip_event_rule",
                return_value=False,
            ),
            patch.object(
                folio_model,
                "_pms_notification_create_event_log",
                side_effect=AssertionError("a silenced rule must not create its log"),
            ),
        ):
            with watching(self.env.cr, "simulate") as watch:
                self.env["pms.folio"]._pms_notification_process_event_rule(
                    rec=self.env["pms.folio"].browse(),
                    rule=rule,
                    prop=None,
                    event_type="on_create",
                )
        self.assertEqual(len(watch.rules), 1)
        self.assertEqual(watch.rules[0]["event"], "on_create")

    def test_watch_blocks_network_and_cursor_ends(self):
        cr = self.env.cr
        with watching(cr, "simulate") as watch:
            with self.assertRaises(NetworkBlocked):
                socket.create_connection(("127.0.0.1", 9), timeout=1)
            with self.assertRaises(CursorEndBlocked):
                cr.commit()
            with self.assertRaises(CursorEndBlocked):
                cr.rollback()
        self.assertEqual(watch.network, ["127.0.0.1:9"])
        self.assertEqual(watch.cursor_ends, ["commit", "rollback"])
        self.assertIsNone(current_watch())
        self.assertNotIn("commit", vars(cr))
        # Applying lets the network through: only the cursor ends are refused.
        with watching(cr, "apply") as watch:
            self.assertFalse(watch.silenced)
            with self.assertRaises(CursorEndBlocked):
                cr.commit()

    def test_sequences(self):
        blocked = self.env["ir.sequence"].create(
            {
                "name": "Explorer gapless",
                "code": "explorer.test.gapless",
                "implementation": "standard",
            }
        )
        other = self.env["ir.sequence"].create(
            {
                "name": "Explorer other",
                "code": "explorer.test.other",
                "implementation": "standard",
            }
        )
        with watching(self.env.cr, "simulate", [blocked.code]) as watch:
            other.next_by_id()
            with self.assertRaises(UserError):
                blocked.next_by_id()
        self.assertEqual(watch.sequences.get("explorer.test.other"), 1)
        self.assertEqual(watch.blocked_sequences, ["explorer.test.gapless"])

    def test_instructions(self):
        server = self.env["mcp.server"].create(
            {
                "name": "Explorer write test",
                "tool_ids": [(6, 0, [self.tools["sql"].id])],
            }
        )
        self.assertNotIn("explorer_undo", server._get_instructions())
        server.tool_ids = [(4, self.tools["write"].id)]
        self.assertIn(EXPLORER_WRITE_INSTRUCTIONS.strip(), server._get_instructions())

    def test_plain_values(self):
        self.assertEqual(_plain(256.34000000000003), 256.34)
        self.assertEqual(_plain((1, "x")), [1, "x"])

    def test_outbox_in_words(self):
        tools = self.env["pms.ai.tools"]
        cases = {
            ("root.pms.wubook.prices", "channel.wubook.product.pricelist"): (
                "export of prices to WuBook"
            ),
            ("root.pms.wubook.avail", "channel.wubook.pms.property.availability"): (
                "export of availability to WuBook"
            ),
            ("root.pms.wubook.rules", "channel.wubook.pms.availability.plan"): (
                "export of restrictions to WuBook"
            ),
            ("root.pms.wubook.others", "channel.wubook.pms.room.type"): (
                "exchange with WuBook"
            ),
            ("root.pms.channex.bookings", "channel.channex.backend"): (
                "exchange with Channex"
            ),
            ("root.pos_order_validate_sii", "pos.order"): (
                "submission to the SII of the tax agency"
            ),
            ("root", "lock.code"): "sync of door codes with the locks",
            # A channel is matched whole: this one is not WuBook's.
            ("root.pms.wubookish", "res.partner"): "Some job",
        }
        for (channel, model_name), label in cases.items():
            self.assertEqual(
                tools._explorer_job_label(channel, model_name, "Some job"), label
            )
        with watching(self.env.cr, "apply") as watch:
            self.env["mail.mail"].sudo().create(
                {"subject": "Explorer outbox", "email_to": "guest@example.com"}
            )
        outbox = tools._explorer_outbox(watch)
        self.assertEqual(outbox["mail.mail"]["what"], {"emails": 1})
        effects = {"outbox": outbox, "pending_at_commit": [], "network": []}
        self.assertEqual(tools._explorer_leaks(effects), ["emails (1)"])

    def test_model_vetoes(self):
        for name in (
            "res.users",
            "ir.config_parameter",
            "channel.backend",
            "channel.channex.backend",
            "channel.channex.backend.type",
            "channel.wubook.pms.property",
            "channel.connect.wizard",
            "mail.message",
        ):
            self.assertTrue(model_denied(name), name)
        for name in (
            "res.partner",
            "mail.activity",
            "channel.channex.pms.property",
            "channel.channex.product.pricelist",
            "channel.channex.ota",
            "pms.massive.changes.wizard",
        ):
            self.assertFalse(model_denied(name), name)
        self.assertTrue(model_denied("channel.channex.ota", ["channel.channex.ota"]))
