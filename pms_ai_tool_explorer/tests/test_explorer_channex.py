import json
import unittest

import odoo
from odoo.exceptions import AccessError, UserError
from odoo.tests import get_db_name, new_test_user, tagged

from odoo.addons.pms_ai_tool.tools import PARAM_WRITE_ENABLED

from ..watch import watching

try:
    from odoo.addons.connector_pms_channex.tests.common import ChannexConnectorCase
except ImportError:  # pragma: no cover - the connector is not in the addons path
    ChannexConnectorCase = unittest.TestCase


@tagged("post_install", "-at_install")
class TestExplorerChannex(ChannexConnectorCase):
    """The two actions of Channex that are not simulated, against the fake
    Channex of the connector's tests. Skipped without connector_pms_channex."""

    @classmethod
    def setUpClass(cls):
        if (
            ChannexConnectorCase is unittest.TestCase
            or "channel.channex.backend" not in odoo.registry(get_db_name())
        ):
            raise unittest.SkipTest("connector_pms_channex is not installed")
        super().setUpClass()
        cls.writer = new_test_user(
            cls.env,
            login="explorer_channex_writer",
            groups="base.group_user,base.group_system,pms.group_pms_manager,"
            "connector.group_connector_manager,"
            "pms_ai_tool_explorer.group_explorer_write",
        )
        # Like the people of the hotel: its company and the property allowed.
        cls.writer.write(
            {
                "company_ids": [(4, cls.company.id)],
                "company_id": cls.company.id,
                "pms_property_ids": [(4, cls.pms_property.id)],
                "pms_property_id": cls.pms_property.id,
            }
        )
        cls.env["ir.config_parameter"].sudo().set_param(PARAM_WRITE_ENABLED, "True")
        cls.tool = cls.env.ref("pms_ai_tool_explorer.ai_tool_explorer_write")
        cls.tool.sudo().write(
            {"write_enabled": True, "allowed_user_ids": [(6, 0, cls.writer.ids)]}
        )

    def _write(self, confirm_with=None, **kwargs):
        kwargs.setdefault("purpose", "Channex test")
        if confirm_with:
            kwargs.update(
                confirm=True,
                confirmation_token=confirm_with["confirmation"]["confirmation_token"],
            )
        return self.tool.with_user(self.writer)._execute_tool(**kwargs)

    def _connect_args(self, **values):
        return {
            "operation": "wizard",
            "model": "channel.connect.wizard",
            "method": "action_connect",
            "values_json": json.dumps(
                dict(
                    {
                        "res_model": "pms.property",
                        "res_id": self.pms_property.id,
                        "backend_id": self.backend.parent_id.id,
                        "mode": "new",
                    },
                    **values,
                )
            ),
        }

    def _binding(self):
        return self.env["channel.channex.pms.property"].search(
            [("odoo_id", "=", self.pms_property.id)]
        )

    def test_connect_then_synchronise(self):
        args = self._connect_args()
        preview = self._write(**args)
        self.assertTrue(preview["result"]["unsimulated"])
        self.assertFalse(preview["result"]["described"]["already_connected"])
        self.assertFalse(self.server.calls, "the preview must not talk to Channex")
        self.assertFalse(self._binding())
        applied = self._write(confirm_with=preview, **args)
        self.assertFalse(applied["result"]["undoable"])
        self.assertTrue(self._binding().external_id)
        self.assertTrue(self.server.calls)
        sync = {
            "operation": "call",
            "model": "channel.channex.backend",
            "method": "action_channex_sync_all",
            "record_ids": [self.backend.id],
        }
        preview = self._write(**sync)
        self.assertTrue(preview["result"]["described"]["property_connected"])
        self._write(confirm_with=preview, **sync)
        self.assertTrue(self.backend.channex_full_sync_date)

    def test_a_pricelist_is_connected_by_its_binding(self):
        self._write(
            confirm_with=self._write(**self._connect_args()), **self._connect_args()
        )
        args = {
            "operation": "create",
            "model": "channel.channex.product.pricelist",
            "values_json": json.dumps(
                {"odoo_id": self.pricelist.id, "backend_id": self.backend.id}
            ),
        }
        preview = self._write(**args)
        self.assertFalse(preview["result"].get("unsimulated"))
        self.assertEqual(
            preview["result"]["created"].get("channel.channex.product.pricelist"), 1
        )
        self._write(confirm_with=preview, **args)
        self.assertEqual(self.backend.channex_pricelist_ids, self.pricelist)

    def test_refusals(self):
        with self.assertRaises(UserError):
            self._write(mode="silent", **self._connect_args())
        with self.assertRaises(UserError):
            self._write(**self._connect_args(res_model="pms.room.type"))
        with self.assertRaises(UserError):
            self._write(**self._connect_args(mode="existing"))
        with self.assertRaises(AccessError):
            self._write(
                operation="write",
                model="channel.channex.backend",
                record_ids=[self.backend.id],
                values_json=json.dumps({"api_key": "stolen"}),
            )
        with self.assertRaises(AccessError):
            self._write(
                operation="call",
                model="channel.channex.backend",
                method="action_test_connection",
                record_ids=[self.backend.id],
            )
        self.assertFalse(self._binding())

    def test_channex_jobs_in_words(self):
        with watching(self.env.cr, "apply") as watch:
            self.backend._channex_schedule_ari("restrictions")
        outbox = self.env["pms.ai.tools"]._explorer_outbox(watch)
        self.assertEqual(
            outbox["queue.job"]["what"],
            {"export of prices, availability and restrictions to Channex": 1},
        )
