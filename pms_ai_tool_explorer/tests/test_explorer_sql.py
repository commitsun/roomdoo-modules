import base64
import csv
import io

from odoo import SUPERUSER_ID, api
from odoo.exceptions import AccessError, UserError
from odoo.sql_db import db_connect
from odoo.tests import tagged
from odoo.tests.common import get_db_name
from odoo.tools import mute_logger

from ..models.pms_ai_tools_explorer import PARAM_MAX_CALLS_PER_HOUR
from ..models.pms_ai_tools_sql import (
    LOCK_NAMESPACE,
    PARAM_MAX_PLAN_COST,
    PARAM_SQL_ENABLED,
    PARAM_SQL_TIMEOUT,
)
from .common import ExplorerCase

PURPOSE = "¿Cuántos usuarios tengo?"


# After every module is installed: the permissions cover all the models.
@tagged("post_install", "-at_install")
class TestExplorerSql(ExplorerCase):
    def _sql(self, query, user=None, **kwargs):
        return self._run(
            "sql", user or self.reader, query=query, purpose=PURPOSE, **kwargs
        )

    def test_reads_and_logs_the_question(self):
        query = f"SELECT login FROM res_users WHERE login = '{self.reader.login}'"
        answer = self._sql(query)
        self.assertEqual(answer["environment"], "test")
        self.assertEqual(answer["result"]["columns"], ["login"])
        self.assertEqual(answer["result"]["rows"], [[self.reader.login]])
        self.assertIn("res_users", answer["result"]["relations"])
        self.assertFalse(answer["result"]["truncated"])
        log = self._committed_logs(self.reader, "sql")[0]
        self.assertEqual(log["state"], "done")
        self.assertEqual(log["purpose"], PURPOSE)
        self.assertEqual(log["payload"], query)
        self.assertIn("res_users", log["relations"])
        self.assertEqual(log["row_count"], 1)
        self.assertTrue(log["fingerprint"])

    def test_rows_are_limited_and_counted(self):
        answer = self._sql(
            "SELECT generate_series(1, 30) AS n", max_rows=10, count=True
        )
        result = answer["result"]
        self.assertEqual(len(result["rows"]), 10)
        self.assertTrue(result["truncated"])
        self.assertEqual(result["total"], 30)
        self.assertTrue(answer["warnings"])

    def test_only_reads_pass(self):
        for query in (
            "DELETE FROM res_country",
            "SELECT 1; SELECT 2",
            "SELECT set_config('role', 'odoo', true)",
            "SELECT pg_read_file('/etc/hostname')",
        ):
            with self.subTest(query=query), self.assertRaises(UserError):
                self._sql(query)
        failed = [
            log
            for log in self._committed_logs(self.reader, "sql")
            if log["state"] == "failed"
        ]
        self.assertGreaterEqual(len(failed), 4)

    @mute_logger("odoo.addons.pms_ai_tool.tools")
    def test_the_database_refuses_what_the_checks_miss(self):
        # A write hidden in a WITH passes the text checks: the database stops it.
        with self.assertRaisesRegex(UserError, "only reads|refused"):
            self._sql(
                "WITH gone AS (DELETE FROM res_country WHERE false RETURNING 1) "
                "SELECT * FROM gone"
            )
        answer = self._sql("SELECT current_setting('is_superuser') AS su")
        self.assertEqual(answer["result"]["rows"], [["off"]])

    def test_hidden_columns_and_tables(self):
        with self.assertRaisesRegex(UserError, "login"):
            self._sql("SELECT * FROM res_users")
        with self.assertRaisesRegex(UserError, "login"):
            self._sql("SELECT password FROM res_users")
        with self.assertRaisesRegex(UserError, "ir_config_parameter"):
            self._sql("SELECT key FROM ir_config_parameter")
        with self.assertRaisesRegex(UserError, "res_partner_bank"):
            self._sql("SELECT acc_number FROM res_partner_bank")

    def test_timeout_and_cost(self):
        params = self.env["ir.config_parameter"].sudo()
        params.set_param(PARAM_SQL_TIMEOUT, "200")
        # The planner thinks a recursive query is cheap: it runs into the timeout.
        with self.assertRaisesRegex(UserError, "cancelled"):
            self._sql(
                "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r "
                "WHERE n < 100000000) SELECT count(*) FROM r"
            )
        params.set_param(PARAM_MAX_PLAN_COST, "1")
        with self.assertRaisesRegex(UserError, "too heavy"):
            self._sql("SELECT count(*) FROM res_partner")

    def test_one_query_at_a_time(self):
        with db_connect(get_db_name()).cursor() as cr:
            cr.execute(
                "SELECT pg_advisory_lock(%s, %s)", [LOCK_NAMESPACE, self.reader.id]
            )
            try:
                with self.assertRaisesRegex(UserError, "already have"):
                    self._sql("SELECT 1")
            finally:
                cr.execute(
                    "SELECT pg_advisory_unlock(%s, %s)",
                    [LOCK_NAMESPACE, self.reader.id],
                )

    def test_switches_and_limits(self):
        params = self.env["ir.config_parameter"].sudo()
        params.set_param(PARAM_SQL_ENABLED, "False")
        with self.assertRaisesRegex(UserError, "switched off"):
            self._sql("SELECT 1")
        params.set_param(PARAM_SQL_ENABLED, "True")
        params.set_param(PARAM_MAX_CALLS_PER_HOUR, "0")
        with self.assertRaisesRegex(UserError, "limit"):
            self._sql("SELECT 1")

    def test_only_the_team(self):
        with self.assertRaises(AccessError):
            self._sql("SELECT 1", user=self.outsider)
        log = self._committed_logs(self.outsider, "sql")[0]
        self.assertEqual(log["state"], "failed")

    def test_export_to_csv(self):
        answer = self._sql(
            "SELECT n, 'name ' || n AS name FROM generate_series(1, 30) n", export="csv"
        )
        result = answer["result"]
        self.assertEqual(result["row_count"], 30)
        self.assertEqual(len(result["rows"]), 20)
        self.assertIn("/web/content/", result["export_url"])
        attachment_id = int(
            result["export_url"].split("/web/content/")[1].split("?")[0]
        )
        with db_connect(get_db_name()).cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            attachment = env["ir.attachment"].browse(attachment_id)
            self.assertEqual(attachment.create_uid, self.reader)
            rows = list(
                csv.reader(
                    io.StringIO(base64.b64decode(attachment.datas).decode("utf-8-sig"))
                )
            )
            self.assertEqual(rows[0], ["n", "name"])
            self.assertEqual(len(rows), 31)
            with self.assertRaises(AccessError):
                attachment.with_user(self.outsider).check("read")
        log = self._committed_logs(self.reader, "sql")[0]
        self.assertEqual(log["attachment_id"], attachment_id)
