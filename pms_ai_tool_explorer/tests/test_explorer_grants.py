from odoo.tests import tagged

from ..models.pms_ai_explorer_grants import (
    PARAM_EXCLUDED_COLUMNS,
    PARAM_EXCLUDED_TABLES,
)
from .common import ExplorerCase


# After every module is installed: the permissions cover all the models.
@tagged("post_install", "-at_install")
class TestExplorerGrants(ExplorerCase):
    def _can_read(self, table, column=None):
        if column:
            self.env.cr.execute(
                "SELECT has_column_privilege(%s, %s, %s, 'SELECT')",
                [self.role, f"public.{table}", column],
            )
        else:
            self.env.cr.execute(
                "SELECT has_table_privilege(%s, %s, 'SELECT')",
                [self.role, f"public.{table}"],
            )
        return self.env.cr.fetchone()[0]

    def test_columns_are_granted_one_by_one(self):
        self.assertTrue(self._can_read("res_users", "login"))
        self.assertFalse(self._can_read("res_users", "password"))
        self.assertFalse(self._can_read("res_users"), "never a grant on a whole table")
        self.assertTrue(self._can_read("res_partner", "name"))
        self.assertFalse(self._can_read("res_partner_bank", "acc_number"))
        self.assertTrue(self._can_read("res_partner_bank", "partner_id"))
        self.assertFalse(self._can_read("ir_config_parameter", "key"))
        self.assertFalse(self._can_read("pms_ai_explorer_log", "purpose"))
        self.assertFalse(self._can_read("mcp_server_log", "request"))

    def test_hidden_report(self):
        hidden = {
            (row.relation, row.column or False): row.reason
            for row in self.env["pms.ai.explorer.exclusion"].search([])
        }
        self.assertEqual(hidden[("ir_config_parameter", False)], "table")
        self.assertEqual(hidden[("res_users", "password")], "pattern")
        self.assertEqual(hidden[("res_partner_bank", "acc_number")], "listed")

    def test_parameters_hide_more_and_sync_revokes(self):
        params = self.env["ir.config_parameter"].sudo()
        params.set_param(PARAM_EXCLUDED_COLUMNS, "res_users.login")
        params.set_param(PARAM_EXCLUDED_TABLES, "res_country")
        summary = self.env["pms.ai.explorer.grants"]._explorer_sync_grants()
        self.assertTrue(summary["revoked"])
        self.assertFalse(self._can_read("res_users", "login"))
        self.assertFalse(self._can_read("res_country", "code"))
        self.assertTrue(self._can_read("res_users", "share"))
        reasons = {
            (row.relation, row.column or False): row.reason
            for row in self.env["pms.ai.explorer.exclusion"].search([])
        }
        self.assertEqual(reasons[("res_users", "login")], "parameter")
        self.assertEqual(reasons[("res_country", False)], "parameter")

    def test_a_table_grant_is_replaced_by_columns(self):
        self.env.cr.execute(f'GRANT SELECT ON TABLE res_users TO "{self.role}"')
        self.assertTrue(self._can_read("res_users", "password"))
        self.env["pms.ai.explorer.grants"]._explorer_sync_grants()
        self.assertFalse(self._can_read("res_users", "password"))
        self.assertTrue(self._can_read("res_users", "login"))

    def test_missing_role(self):
        grants = self.env["pms.ai.explorer.grants"]
        self.assertTrue(grants._explorer_role_exists())
        self.assertFalse(grants._explorer_role_exists("ai_explorer_nobody"))
