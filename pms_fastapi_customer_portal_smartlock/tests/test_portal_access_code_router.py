from odoo.addons.pms_fastapi.models.fastapi_endpoint import pms_api_router
from odoo.addons.pms_fastapi_customer_portal.models.fastapi_endpoint import (
    customer_portal_router,
)

from .common import CommonTestPortalAccessCodes

ACCESS_CODE_PATHS = {
    "/portal/{token}/access-codes",
    "/portal/{token}/access-codes/reveal",
}


def _paths(routers):
    return {route.path for router in routers for route in router.routes}


class TestPortalAccessCodeRouter(CommonTestPortalAccessCodes):
    def test_access_code_routes_are_served_only_by_the_portal_app(self):
        portal = self.env["fastapi.endpoint"].new({"app": "customer_portal"})
        staff = self.env["fastapi.endpoint"].new({"app": "pms_api"})

        # The routes live in a router of this module, not in the shared portal
        # router, so a database without this module does not serve them.
        self.assertFalse(ACCESS_CODE_PATHS & _paths([customer_portal_router]))
        self.assertLessEqual(ACCESS_CODE_PATHS, _paths(portal._get_fastapi_routers()))
        self.assertFalse(ACCESS_CODE_PATHS & _paths(staff._get_fastapi_routers()))
        self.assertFalse(ACCESS_CODE_PATHS & _paths([pms_api_router]))
        app_paths = {route.path for route in self.portal_app._get_app().routes}
        self.assertLessEqual(ACCESS_CODE_PATHS, app_paths)
