# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import importlib.util

from odoo.modules.module import get_resource_path
from odoo.tests import tagged

from .common import BookingEngineCase

DOCUMENTATION = ("/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json")


@tagged("post_install", "-at_install")
class TestDocumentation(BookingEngineCase):
    """A public API does not publish its documentation."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.endpoint = cls.env.ref(
            "pms_fastapi_booking_engine.fastapi_endpoint_booking_engine"
        )

    def _assert_not_published(self):
        app = self.endpoint._get_app()
        # Like the dispatcher, which leaves the errors to Odoo
        self.endpoint._clear_fastapi_exception_handlers(app)
        self.default_fastapi_router = None
        with self._create_test_client(app=app) as client:
            for path in DOCUMENTATION:
                with self.subTest(path=path):
                    response = client.get(path)

                    self.assertEqual(response.status_code, 404, response.text)
                    self.assertEqual(
                        response.headers["content-type"], "application/problem+json"
                    )

    def test_documentation_not_published(self):
        self.assertFalse(self.endpoint.expose_doc_urls)
        self._assert_not_published()

    def test_migration_stops_publishing_it(self):
        # Databases that had the engine before, and the endpoint with it
        self.endpoint.expose_doc_urls = True
        path = get_resource_path(
            "pms_fastapi_booking_engine",
            "migrations",
            "16.0.1.3.0",
            "post-migration.py",
        )
        spec = importlib.util.spec_from_file_location("post_migration", path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)

        migration.migrate(self.env.cr, "16.0.1.2.0")

        self.endpoint.invalidate_recordset(["expose_doc_urls"])
        self.assertFalse(self.endpoint.expose_doc_urls)
        self._assert_not_published()
