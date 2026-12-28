from urllib.parse import parse_qs, urlparse

from odoo.addons.pms.tests.common import TestPms


class TestReportUrl(TestPms):
    def test_report_link_logs_in_and_opens_the_production_dashboard(self):
        menu = self.env.ref("pms_api_rest_dashboard_url.default_report_url")
        production = self.env.ref(
            "spreadsheet_dasbhoard_pms.spreadsheet_dashboard_production"
        )

        url = urlparse(menu.generate_url(self.pms_property1))
        query = parse_qs(url.query)

        self.assertEqual(url.path, "/login_portal_token")
        self.assertEqual(query["login"], [self.env.user.login])
        self.assertEqual(
            query["redirect_url"], [f"/odoo/dashboards?dashboard_id={production.id}"]
        )
