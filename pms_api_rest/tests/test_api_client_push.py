# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""Pushes of availability, prices and rules to the PMS API clients.

A client without the endpoint of a call type does not receive that call
(an integration that has been switched off keeps its user, but its URLs
are emptied), and a client that fails must not stop the push to the
other clients.
"""

from datetime import timedelta
from unittest import mock

import requests

from odoo import fields
from odoo.tests import tagged

from odoo.addons.pms.tests.common import TestPms

REQUESTS_POST = "odoo.addons.pms_api_rest.models.pms_property.requests.post"


def ok_response(*args, **kwargs):
    return mock.Mock(ok=True, status_code=200, text="OK")


@tagged("post_install", "-at_install")
class TestApiClientPush(TestPms):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Only the clients of this test receive pushes
        cls.env["res.users"].search([("pms_api_client", "=", True)]).write(
            {"pms_api_client": False}
        )
        cls.room_type_class1.pms_property_ids = [(6, 0, cls.pms_property1.ids)]
        cls.room_type = cls.env["pms.room.type"].create(
            {
                "pms_property_ids": [(6, 0, cls.pms_property1.ids)],
                "name": "Double Push Test",
                "default_code": "DBL_PUSH",
                "class_id": cls.room_type_class1.id,
                "list_price": 50,
            }
        )
        cls.env["pms.room"].create(
            {
                "pms_property_id": cls.pms_property1.id,
                "name": "Room 401",
                "room_type_id": cls.room_type.id,
                "capacity": 2,
            }
        )
        cls.client_a = cls._create_api_client("API Client A", "https://a.example")
        cls.client_b = cls._create_api_client("API Client B", "https://b.example")

    @classmethod
    def _create_api_client(cls, name, base_url):
        client = cls.env["res.users"].create(
            {
                "name": name,
                "login": name.lower().replace(" ", "_"),
                "company_id": cls.company1.id,
                "company_ids": [(6, 0, cls.company1.ids)],
                "pms_property_id": cls.pms_property1.id,
                "pms_property_ids": [(6, 0, cls.pms_property1.ids)],
                "pms_api_client": True,
                "url_endpoint_availability": f"{base_url}/availability",
                "url_endpoint_prices": f"{base_url}/prices",
                "url_endpoint_rules": f"{base_url}/rules",
            }
        )
        cls.env["ota.property.settings"].create(
            {
                "pms_property_id": cls.pms_property1.id,
                "agency_id": client.partner_id.id,
                "main_avail_plan_id": cls.availability_plan1.id,
                "main_pricelist_id": cls.pricelist1.id,
            }
        )
        return client

    def _create_rule(self, date_from=None, date_to=None, **values):
        date_from = date_from or fields.Date.today()
        return self.env["pms.availability.plan.rule"].create(
            {
                "availability_plan_id": self.availability_plan1.id,
                "pms_property_id": self.pms_property1.id,
                "room_type_id": self.room_type.id,
                "date_from": date_from,
                "date_to": date_to or date_from,
                "min_stay": 2,
                **values,
            }
        )

    def _push_window(self, call_type, days, **kwargs):
        today = fields.Date.today()
        self.pms_property1.pms_api_push_window(
            call_type,
            today,
            today + timedelta(days=days),
            room_type_ids=self.room_type.ids,
            **kwargs,
        )

    def _conf(self, client):
        return self.env["ota.property.settings"].search(
            [
                ("pms_property_id", "=", self.pms_property1.id),
                ("agency_id", "=", client.partner_id.id),
            ]
        )

    def _push_logs(self, client):
        return self.env["pms.api.log"].search(
            [("client_id", "=", client.id), ("method", "=", "PUSH")]
        )

    def test_push_batch_skips_client_without_endpoint(self):
        self.client_b.url_endpoint_availability = False
        today = fields.Date.today()
        with mock.patch(REQUESTS_POST, side_effect=ok_response) as post:
            self.env["pms.property"].pms_api_push_batch(
                "availability",
                date_from=fields.Date.to_string(today),
                date_to=fields.Date.to_string(today + timedelta(days=2)),
            )
        self.assertEqual(
            [call.args[0] for call in post.call_args_list],
            [self.client_a.url_endpoint_availability],
        )
        self.assertEqual(self._push_logs(self.client_a).mapped("status"), ["success"])
        self.assertFalse(self._push_logs(self.client_b))

    def test_rule_push_skips_client_without_endpoint(self):
        self.client_b.url_endpoint_rules = False
        self._create_rule()
        with mock.patch(REQUESTS_POST, side_effect=ok_response) as post:
            self.env["pms.property"].pms_cron_rule_push()
        self.assertEqual(
            [call.args[0] for call in post.call_args_list],
            [self.client_a.url_endpoint_rules],
        )
        self.assertEqual(self._push_logs(self.client_a).mapped("status"), ["success"])
        self.assertFalse(self._push_logs(self.client_b))

    def test_rule_push_goes_on_when_a_client_fails(self):
        self._create_rule()

        def post(url, **kwargs):
            if url == self.client_a.url_endpoint_rules:
                raise requests.ConnectionError("Connection refused")
            return ok_response()

        with mock.patch(REQUESTS_POST, side_effect=post) as mocked:
            self.env["pms.property"].pms_cron_rule_push()
        self.assertEqual(mocked.call_count, 2)
        log_a = self._push_logs(self.client_a)
        self.assertEqual(log_a.mapped("status"), ["error"])
        self.assertIn("Connection refused", log_a.response)
        self.assertEqual(self._push_logs(self.client_b).mapped("status"), ["success"])

    def test_restrictions_are_sent_in_runs_of_equal_nights(self):
        today = fields.Date.today()
        self._create_rule(today, today + timedelta(days=2), min_stay=2)
        self._create_rule(
            today + timedelta(days=3), today + timedelta(days=4), min_stay=3
        )
        # A night with no rule is not sent, and the last run is
        self._create_rule(today + timedelta(days=6), min_stay=2)
        rules = self.pms_property1.generate_restrictions_json(
            date_from=today,
            date_to=today + timedelta(days=6),
            pms_property_id=self.pms_property1.id,
            room_type_id=self.room_type.id,
            client=self.client_a,
        )
        self.assertEqual(
            [(rule["date_from"], rule["date_to"], rule["min_stay"]) for rule in rules],
            [
                (str(today), str(today + timedelta(days=2)), 2),
                (str(today + timedelta(days=3)), str(today + timedelta(days=4)), 3),
                (str(today + timedelta(days=6)), str(today + timedelta(days=6)), 2),
            ],
        )

    def test_restrictions_are_the_ones_of_the_main_plan_of_the_client(self):
        other_plan = self.env["pms.availability.plan"].create(
            {"name": "Other plan", "pms_property_ids": [(6, 0, self.pms_property1.ids)]}
        )
        self._create_rule(availability_plan_id=other_plan.id)
        rules = self.pms_property1.generate_restrictions_json(
            date_from=fields.Date.today(),
            date_to=fields.Date.today(),
            pms_property_id=self.pms_property1.id,
            room_type_id=self.room_type.id,
            client=self.client_a,
        )
        self.assertFalse(rules)

    def test_window_push_skips_the_room_types_a_client_excludes(self):
        self._conf(self.client_b).excluded_room_type_ids = [(6, 0, self.room_type.ids)]
        with mock.patch(REQUESTS_POST, side_effect=ok_response) as post:
            self._push_window("availability", 2)
        self.assertEqual(
            [call.args[0] for call in post.call_args_list],
            [self.client_a.url_endpoint_availability],
        )
        log = self._push_logs(self.client_a)
        self.assertEqual(log.request_type, "availability")
        self.assertEqual(log.room_type_ids, self.room_type)

    def test_window_push_sends_restrictions_only_for_the_main_plan(self):
        other_plan = self.env["pms.availability.plan"].create(
            {"name": "Other plan", "pms_property_ids": [(6, 0, self.pms_property1.ids)]}
        )
        self._create_rule()
        with mock.patch(REQUESTS_POST, side_effect=ok_response) as post:
            self._push_window("restrictions", 0, availability_plan_id=other_plan.id)
        self.assertFalse(post.called)
        with mock.patch(REQUESTS_POST, side_effect=ok_response) as post:
            self._push_window(
                "restrictions", 0, availability_plan_id=self.availability_plan1.id
            )
        self.assertEqual(post.call_count, 2)

    def test_window_push_sends_a_month_at_most_per_message(self):
        self.client_b.url_endpoint_availability = False
        today = fields.Date.today()
        with mock.patch(REQUESTS_POST, side_effect=ok_response) as post:
            self._push_window("availability", 44)
        self.assertEqual(post.call_count, 2)
        self.assertEqual(
            [
                (log.target_date_from, log.target_date_to)
                for log in self._push_logs(self.client_a).sorted("target_date_from")
            ],
            [
                (today, today + timedelta(days=29)),
                (today + timedelta(days=30), today + timedelta(days=44)),
            ],
        )

    def test_window_push_goes_on_when_a_client_fails(self):
        def post(url, **kwargs):
            if url == self.client_a.url_endpoint_availability:
                raise requests.ConnectionError("Connection refused")
            return ok_response()

        with mock.patch(REQUESTS_POST, side_effect=post) as mocked:
            self._push_window("availability", 44)
        # Client A: the first message fails and the rest is not tried
        self.assertEqual(mocked.call_count, 3)
        log_a = self._push_logs(self.client_a)
        self.assertEqual(log_a.mapped("status"), ["error"])
        self.assertIn("Connection refused", log_a.response)
        self.assertEqual(
            self._push_logs(self.client_b).mapped("status"), ["success", "success"]
        )

    def test_window_push_of_an_export_is_retried_when_a_client_fails(self):
        from odoo.addons.queue_job.exception import RetryableJobError

        with mock.patch(
            REQUESTS_POST, side_effect=requests.ConnectionError("Connection refused")
        ):
            with self.assertRaises(RetryableJobError):
                self._push_window("availability", 2, retry=True)

    def test_window_push_does_not_go_to_the_past(self):
        self.client_b.url_endpoint_availability = False
        today = fields.Date.today()
        with mock.patch(REQUESTS_POST, side_effect=ok_response) as post:
            self.pms_property1.pms_api_push_window(
                "availability",
                today - timedelta(days=10),
                today - timedelta(days=1),
                room_type_ids=self.room_type.ids,
            )
            self.pms_property1.pms_api_push_window(
                "availability",
                today - timedelta(days=10),
                today,
                room_type_ids=self.room_type.ids,
            )
        self.assertEqual(post.call_count, 1)
        self.assertEqual(self._push_logs(self.client_a).target_date_from, today)

    def test_push_batch_logs_a_client_with_nothing_to_push(self):
        for client in (self.client_a, self.client_b):
            self._conf(client).excluded_room_type_ids = [(6, 0, self.room_type.ids)]
        today = fields.Date.today()
        with mock.patch(REQUESTS_POST, side_effect=ok_response) as post:
            self.env["pms.property"].pms_api_push_batch(
                "availability",
                date_from=fields.Date.to_string(today),
                date_to=fields.Date.to_string(today + timedelta(days=2)),
            )
        self.assertFalse(post.called)
        for client in (self.client_a, self.client_b):
            log = self._push_logs(client)
            self.assertEqual(log.status, "success")
            self.assertEqual(log.response, "empty payload - nothing to push")
