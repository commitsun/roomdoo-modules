# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""Portal users and the RPC of the back office.

A portal user may make the calls of the portal pages through ``/web/dataset``
and nothing else: anything else is logged, and refused when the guard is
enforced. Internal users are never affected.
"""
import json

from odoo import Command
from odoo.tests import HttpCase, tagged

from odoo.addons.pms_api_rest.controllers.portal_rpc import (
    PARAM_PORTAL_RPC_ALLOW,
    PARAM_PORTAL_RPC_MODE,
)

GUARD_LOGGER = "odoo.addons.pms_api_rest.controllers.portal_rpc"
PORTAL_PASSWORD = "portal-rpc-secret"
INTERNAL_PASSWORD = "internal-rpc-secret"
REFUSED = "odoo.exceptions.AccessDenied"


@tagged("post_install", "-at_install")
class TestPortalRpcGuard(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        users = cls.env["res.users"].with_context(no_reset_password=True)
        cls.portal_user = users.create(
            {
                "name": "Portal Receptionist",
                "login": "portal.rpc@example.org",
                "email": "portal.rpc@example.org",
                "password": PORTAL_PASSWORD,
                "pms_api_user_role": "receptionist",
                "groups_id": [Command.set([cls.env.ref("base.group_portal").id])],
            }
        )
        cls.internal_user = users.create(
            {
                "name": "Internal Staff",
                "login": "internal.rpc@example.org",
                "email": "internal.rpc@example.org",
                "password": INTERNAL_PASSWORD,
                "groups_id": [
                    Command.set(
                        [
                            cls.env.ref("base.group_user").id,
                            cls.env.ref("base.group_partner_manager").id,
                        ]
                    )
                ],
            }
        )
        cls.contact = cls.env["res.partner"].create(
            {"name": "Shared Contact", "email": "shared.contact@example.org"}
        )

    def _set_mode(self, mode):
        self.env["ir.config_parameter"].sudo().set_param(PARAM_PORTAL_RPC_MODE, mode)

    def _as_portal(self):
        self.authenticate(self.portal_user.login, PORTAL_PASSWORD)

    def _as_internal(self):
        self.authenticate(self.internal_user.login, INTERNAL_PASSWORD)

    def _rpc(self, path, **params):
        response = self.url_open(
            path,
            data=json.dumps(
                {"jsonrpc": "2.0", "method": "call", "id": 1, "params": params}
            ),
            headers={"Content-Type": "application/json"},
        )
        return response.json()

    def _call_kw(self, model, method, args=None, path=None):
        return self._rpc(
            path or f"/web/dataset/call_kw/{model}/{method}",
            model=model,
            method=method,
            args=args or [],
            kwargs={},
        )

    def _read_contacts(self):
        return self._call_kw(
            "res.partner", "search_read", [[("id", "=", self.contact.id)], ["email"]]
        )

    def _assert_refused(self, answer):
        self.assertNotIn("result", answer)
        self.assertEqual(answer["error"]["data"]["name"], REFUSED)

    def _assert_served(self, answer):
        self.assertNotIn("error", answer)
        self.assertIn("result", answer)

    def _assert_logged_once(self, logs, verdict, model, method):
        self.assertEqual(len(logs.records), 1, logs.output)
        line = logs.records[0].getMessage()
        self.assertIn(f"Portal RPC {verdict}:", line)
        self.assertIn(f"uid={self.portal_user.id} ", line)
        self.assertIn(f"model={model!r} ", line)
        self.assertIn(f"method={method!r} ", line)

    # Internal users

    def test_internal_user_is_untouched_when_enforced(self):
        self._set_mode("enforce")
        self._as_internal()

        with self.assertNoLogs(GUARD_LOGGER, level="WARNING"):
            answer = self._read_contacts()

        self._assert_served(answer)
        self.assertEqual(answer["result"][0]["email"], "shared.contact@example.org")

    # Portal users, calls of the portal pages

    def test_portal_page_call_is_served_when_enforced(self):
        self._set_mode("enforce")
        self._as_portal()

        with self.assertNoLogs(GUARD_LOGGER, level="WARNING"):
            answer = self._call_kw("res.users", "has_group", ["base.group_portal"])

        self._assert_served(answer)
        self.assertTrue(answer["result"])

    def test_portal_security_page_call_is_served_when_enforced(self):
        """Enabling two-factor first asks for the password: the guard lets the
        wizard through and the password check stays Odoo's."""
        self._set_mode("enforce")
        self._as_portal()

        with self.assertNoLogs(GUARD_LOGGER, level="WARNING"):
            answer = self._call_kw(
                "res.users", "action_totp_enable_wizard", [[self.portal_user.id]]
            )

        self._assert_served(answer)
        self.assertEqual(answer["result"]["res_model"], "res.users.identitycheck")

    # Portal users, any other call

    def test_unset_mode_logs_and_serves(self):
        self.env["ir.config_parameter"].sudo().search(
            [("key", "=", PARAM_PORTAL_RPC_MODE)]
        ).unlink()
        self._as_portal()

        with self.assertLogs(GUARD_LOGGER, level="WARNING") as logs:
            answer = self._read_contacts()

        self._assert_served(answer)
        self._assert_logged_once(logs, "would be refused", "res.partner", "search_read")

    def test_log_mode_logs_and_serves(self):
        self._set_mode("log")
        self._as_portal()

        with self.assertLogs(GUARD_LOGGER, level="WARNING") as logs:
            answer = self._read_contacts()

        self._assert_served(answer)
        self._assert_logged_once(logs, "would be refused", "res.partner", "search_read")

    def test_unknown_mode_works_as_log(self):
        self._set_mode("Enforced please")
        self._as_portal()

        with self.assertLogs(GUARD_LOGGER, level="WARNING") as logs:
            answer = self._read_contacts()

        self._assert_served(answer)
        self._assert_logged_once(logs, "would be refused", "res.partner", "search_read")

    def test_off_mode_does_nothing(self):
        self._set_mode("off")
        self._as_portal()

        with self.assertNoLogs(GUARD_LOGGER, level="WARNING"):
            answer = self._read_contacts()

        self._assert_served(answer)

    def test_enforce_mode_logs_and_refuses(self):
        self._set_mode(" Enforce ")
        self._as_portal()

        with self.assertLogs(GUARD_LOGGER, level="WARNING") as logs:
            answer = self._read_contacts()

        self._assert_refused(answer)
        self._assert_logged_once(logs, "refused", "res.partner", "search_read")

    def test_enforce_mode_refuses_a_write_before_it_happens(self):
        self._set_mode("enforce")
        self._as_portal()

        with self.assertLogs(GUARD_LOGGER, level="WARNING") as logs:
            answer = self._rpc(
                "/web/dataset/call_button",
                model="res.partner",
                method="unlink",
                args=[[self.contact.id]],
                kwargs={},
            )

        self._assert_refused(answer)
        self._assert_logged_once(logs, "refused", "res.partner", "unlink")
        self.assertTrue(self.contact.exists())

    def test_enforce_mode_covers_every_dataset_route(self):
        self._set_mode("enforce")
        self._as_portal()
        contact = self.contact.id
        calls = {
            "/web/dataset/call_kw": (
                {
                    "model": "res.partner",
                    "method": "read",
                    "args": [[contact], ["email"]],
                    "kwargs": {},
                },
                "read",
            ),
            "/web/dataset/call": (
                {
                    "model": "res.partner",
                    "method": "read",
                    "args": [[contact], ["email"]],
                },
                "read",
            ),
            "/web/dataset/search_read": (
                {"model": "res.partner", "fields": ["email"], "domain": []},
                "web_search_read",
            ),
            "/web/dataset/load": (
                {"model": "res.partner", "id": contact, "fields": ["email"]},
                "read",
            ),
            "/web/dataset/resequence": (
                {"model": "res.partner", "ids": [contact], "field": "color"},
                "resequence",
            ),
        }
        for path, (params, method) in calls.items():
            with self.subTest(path=path):
                with self.assertLogs(GUARD_LOGGER, level="WARNING") as logs:
                    answer = self._rpc(path, **params)

                self._assert_refused(answer)
                self._assert_logged_once(logs, "refused", "res.partner", method)
        self.assertEqual(self.contact.color, 0)

    def test_the_body_counts_not_the_path(self):
        """The path of call_kw is only a label: an allowed one does not let a
        call of another model through."""
        self._set_mode("enforce")
        self._as_portal()

        with self.assertLogs(GUARD_LOGGER, level="WARNING") as logs:
            answer = self._call_kw(
                "res.partner",
                "search_read",
                [[], ["email"]],
                path="/web/dataset/call_kw/res.users/has_group",
            )

        self._assert_refused(answer)
        self._assert_logged_once(logs, "refused", "res.partner", "search_read")

    def test_extra_pairs_are_allowed_by_parameter(self):
        self._set_mode("enforce")
        self.env["ir.config_parameter"].sudo().set_param(
            PARAM_PORTAL_RPC_ALLOW, "project.task/read, res.partner/name_search"
        )
        self._as_portal()

        with self.assertNoLogs(GUARD_LOGGER, level="WARNING"):
            answer = self._call_kw("res.partner", "name_search", ["Shared"])

        self._assert_served(answer)

        with self.assertLogs(GUARD_LOGGER, level="WARNING") as logs:
            answer = self._read_contacts()

        self._assert_refused(answer)
        self._assert_logged_once(logs, "refused", "res.partner", "search_read")
