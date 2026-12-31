from fastapi.middleware.cors import CORSMiddleware

from odoo import fields, models

from ..router import legacy_router, sorted_legacy_router

APP_NAME = "pms_legacy_api"


class FastapiEndpoint(models.Model):
    _inherit = "fastapi.endpoint"

    app: str = fields.Selection(
        selection_add=[(APP_NAME, "PMS legacy API")],
        ondelete={APP_NAME: "cascade"},
    )

    def _get_fastapi_routers(self):
        if self.app == APP_NAME:
            return [sorted_legacy_router(self._get_pms_legacy_api_routers())]
        return super()._get_fastapi_routers()

    def _get_pms_legacy_api_routers(self):
        """The routers of the legacy PMS API, which modules adding routes
        extend with theirs."""
        return [legacy_router]

    def _get_routing_info(self):
        res = super()._get_routing_info()
        if self.app == APP_NAME:
            # As base_rest was told for this API: nothing reads the Odoo
            # session, so none is saved.
            res["save_session"] = False
        return res

    def _get_app(self):
        app = super()._get_app()
        if self.app == APP_NAME:
            origins = self.env["ir.http"]._pms_api_rest_allowed_origins()
            if origins:
                # Cookie based authentication needs concrete origins: browsers
                # reject a credentialed response whose origin is "*".
                app.add_middleware(
                    CORSMiddleware,
                    allow_origins=origins,
                    allow_credentials=True,
                    allow_methods=["*"],
                    allow_headers=["*"],
                )
            else:
                app.add_middleware(
                    CORSMiddleware,
                    allow_origins=["*"],
                    allow_methods=["*"],
                    allow_headers=["*"],
                )
        return app

    def _prepare_fastapi_app_params(self):
        params = super()._prepare_fastapi_app_params()
        if self.app == APP_NAME:
            # Every path is registered with and without its trailing slash, so
            # nothing has to be redirected.
            params["redirect_slashes"] = False
        return params

    def _pms_legacy_api_serves(self, path):
        """Whether the path is served by the app of the legacy PMS API."""
        endpoint = self.sudo()._get_endpoint(path)
        return bool(endpoint) and endpoint.app == APP_NAME
