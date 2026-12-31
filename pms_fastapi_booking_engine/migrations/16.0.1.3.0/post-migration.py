# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """The endpoint of the engine is data that updates leave alone: stop
    publishing the documentation of the endpoints that already exist."""
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    endpoints = (
        env["fastapi.endpoint"]
        .with_context(active_test=False)
        .search([("app", "=", "pms_booking_engine"), ("expose_doc_urls", "=", True)])
    )
    # Writing it resets the app of the endpoints in every worker
    endpoints.write({"expose_doc_urls": False})
