from fastapi import status

from odoo.exceptions import AccessDenied

from odoo.addons.fastapi.error_handlers import convert_exception_to_status_body
from odoo.addons.pms_fastapi.tests.common import CommonTestPmsApi


class TestLinksEndpoints(CommonTestPmsApi):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.test_link = cls.env["roomdoo.app.menu"].create(
            {"name": "test_url", "base_url": "https://anyurl.com/"}
        )
        # A property of the same company the test user does not work at.
        cls.other_property = cls.env["pms.property"].create(
            {
                "name": "Property 2",
                "company_id": cls.test_company.id,
                "default_pricelist_id": cls.test_pricelist.id,
            }
        )

    def test_get_links(self):
        with self._create_test_client() as test_client:
            response = self._login(test_client)
            response = test_client.get(f"/pms-properties/{self.test_property.id}/links")
            self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)

    def test_render_link(self):
        with self._create_test_client() as test_client:
            response = self._login(test_client)
            response = test_client.get(
                f"/pms-properties/{self.test_property.id}/links/{self.test_link.id}"
            )
            self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
            self.assertEqual(response.json(), self.test_link.base_url)

    # Scope: the user's properties, and only the links the list gives

    def _listed_ids(self, test_client, property_id):
        response = test_client.get(f"/pms-properties/{property_id}/links")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        return [link["id"] for link in response.json()]

    def test_links_of_another_or_a_missing_property_are_refused(self):
        other_property = self.other_property
        missing_id = self.env["pms.property"].search([], order="id desc", limit=1).id
        with self._create_test_client() as test_client:
            self._login(test_client)
            for property_id in (other_property.id, missing_id + 1000, 0):
                for url in (
                    f"/pms-properties/{property_id}/links",
                    f"/pms-properties/{property_id}/links/{self.test_link.id}",
                ):
                    with self.subTest(url=url):
                        # The test client stops at the exception; outside tests
                        # the Odoo dispatcher turns it into the 403 below.
                        with self.assertRaises(AccessDenied):
                            test_client.get(url)
        self.assertEqual(
            convert_exception_to_status_body(AccessDenied()),
            (status.HTTP_403_FORBIDDEN, {"detail": "AccessError"}),
        )

    def test_a_link_of_another_property_is_not_rendered(self):
        other_property = self.other_property
        other_link = self.env["roomdoo.app.menu"].create(
            {
                "name": "other_url",
                "base_url": "https://other.example.org/",
                "property_ids": [(6, 0, other_property.ids)],
            }
        )
        with self._create_test_client() as test_client:
            self._login(test_client)
            listed = self._listed_ids(test_client, self.test_property.id)
            self.assertIn(self.test_link.id, listed)
            self.assertNotIn(other_link.id, listed)
            response = test_client.get(
                f"/pms-properties/{self.test_property.id}/links/{other_link.id}"
            )
            self.assertEqual(
                response.status_code, status.HTTP_404_NOT_FOUND, response.text
            )
            self.assertEqual(response.json(), {"detail": "menu not found"})

    def test_the_reports_link_is_rendered_only_for_internal_users(self):
        report_link = self.env["roomdoo.app.menu"].create(
            {
                "name": "reports_url",
                "base_url": "https://reports.example.org/",
                "report_url": True,
                "property_ids": [(6, 0, self.test_property.ids)],
            }
        )
        url = f"/pms-properties/{self.test_property.id}/links/{report_link.id}"
        with self._create_test_client() as test_client:
            self._login(test_client)
            self.assertIn(
                report_link.id, self._listed_ids(test_client, self.test_property.id)
            )
            response = test_client.get(url)
            self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
            self.assertEqual(response.json(), report_link.base_url)
        self.test_user.sudo().write(
            {
                "groups_id": [(6, 0, [self.env.ref("base.group_portal").id])],
                "pms_api_user_role": "receptionist",
            }
        )
        with self._create_test_client() as test_client:
            self._login(test_client)
            listed = self._listed_ids(test_client, self.test_property.id)
            self.assertIn(self.test_link.id, listed)
            self.assertNotIn(report_link.id, listed)
            response = test_client.get(url)
            self.assertEqual(
                response.status_code, status.HTTP_404_NOT_FOUND, response.text
            )
