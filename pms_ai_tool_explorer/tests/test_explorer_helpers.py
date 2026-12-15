from decimal import Decimal

from odoo.tests.common import BaseCase

from ..explorer import (
    SqlCheckError,
    check_select,
    fingerprint,
    plan_summary,
    redact_lines,
    sql_fingerprint,
    to_json_value,
)


class TestExplorerHelpers(BaseCase):
    def test_reads_are_accepted(self):
        for query, expected in (
            ("SELECT 1", "SELECT 1"),
            ("select 1;  ", "select 1"),
            ("WITH x AS (SELECT 1) SELECT * FROM x", None),
            ("(SELECT 1) UNION (SELECT 2)", None),
            ("VALUES (1), (2)", None),
            ("TABLE res_country", None),
            ("SELECT 'a;b', $$;$$, $tag$;$tag$, E'it\\'s;', \"we;ird\" FROM t", None),
            ("/* a /* nested; */ */ SELECT 1 -- end;", "SELECT 1"),
        ):
            with self.subTest(query=query):
                statement = check_select(query)
                if expected:
                    self.assertEqual(statement, expected)

    def test_everything_else_is_refused(self):
        for query, code in (
            ("", "empty"),
            ("  -- nothing\n ;", "empty"),
            ("SELECT 1; DELETE FROM res_partner", "several"),
            ("DELETE FROM res_partner", "not_read"),
            ("COPY (SELECT 1) TO PROGRAM 'id'", "not_read"),
            ("SET ROLE odoo", "not_read"),
            ("SELECT set_config('role', 'odoo', true)", "function"),
            ("SELECT pg_read_file('/etc/passwd')", "function"),
            ("SELECT * FROM dblink('x', 'select 1') AS t(a int)", "function"),
            ("SELECT public.dblink_exec('x', 'delete')", "function"),
            ("SELECT \"dblink\"('x')", "function"),
            ("SELECT query_to_xml('select 1', true, true, '')", "function"),
            ("SELECT pg_sleep(10)", "function"),
            ("SELECT lo_import('/etc/passwd')", "function"),
            ("SELECT 'open", "unclosed_text"),
            ("SELECT $x$ open", "unclosed_text"),
            ('SELECT "open', "unclosed_name"),
            ("SELECT /* open", "unclosed_comment"),
        ):
            with self.subTest(query=query), self.assertRaises(SqlCheckError) as caught:
                check_select(query)
            self.assertEqual(caught.exception.code, code)

    def test_functions_in_texts_are_not_calls(self):
        self.assertTrue(check_select("SELECT 'dblink(x)' AS name"))

    def test_fingerprint_ignores_values_and_spacing(self):
        first = sql_fingerprint(
            "SELECT * FROM t WHERE id IN (1,2,3) AND name='x' AND d > '2026-01-01'"
        )
        second = sql_fingerprint(
            "select *  from t\n where id in (7, 8) and name = 'yy' and d>'2025-12-31'"
        )
        other = sql_fingerprint("select * from t where id in (7, 8) and code = 'yy'")
        self.assertEqual(first[0], second[0])
        self.assertNotEqual(first[0], other[0])
        self.assertEqual(
            fingerprint("schema", "table", "RES_partner"),
            fingerprint("schema", "table", "res_partner"),
        )

    def test_secrets_are_redacted(self):
        lines = redact_lines(
            [
                'API_KEY = "abcd1234efgh5678ijkl"',
                'PARAM_TOKEN = "pms_bookai.api_token"',
                'url = "https://user:secretpass@host/x"',
                "-----BEGIN RSA PRIVATE KEY-----",
                "MIIEowIBAAKCAQEA",
                "-----END RSA PRIVATE KEY-----",
                'key = "AKIAABCDEFGHIJKLMNOP"',
            ]
        )
        self.assertEqual(lines[0], 'API_KEY = "***"')
        self.assertEqual(lines[1], 'PARAM_TOKEN = "pms_bookai.api_token"')
        self.assertEqual(lines[2], 'url = "https://user:***@host/x"')
        self.assertEqual(lines[4], "***")
        self.assertEqual(lines[6], 'key = "AKIA***"')
        self.assertEqual(len(lines), 7)

    def test_values_become_bounded_json(self):
        self.assertEqual(to_json_value(Decimal("12.50"), 10), 12.5)
        self.assertEqual(to_json_value(b"abc", 10), "<binary, 3 bytes>")
        self.assertEqual(to_json_value("x" * 20, 5), "xxxx…")
        self.assertEqual(to_json_value({"es_ES": "Hola"}, 50), {"es_ES": "Hola"})
        self.assertEqual(to_json_value(float("nan"), 10), "nan")

    def test_plan_summary(self):
        plan = [
            {
                "Plan": {
                    "Total Cost": 12.5,
                    "Relation Name": "a",
                    "Plans": [{"Relation Name": "b", "Plans": [{}]}],
                }
            }
        ]
        self.assertEqual(plan_summary(plan), (12.5, {"a", "b"}))
