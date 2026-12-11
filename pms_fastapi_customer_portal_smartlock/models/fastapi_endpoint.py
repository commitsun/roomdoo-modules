from fastapi import APIRouter

from odoo import api, models

from odoo.addons.pms_fastapi_customer_portal.models.fastapi_endpoint import APP_NAME


class FastapiEndpoint(models.Model):
    _inherit = "fastapi.endpoint"

    @api.model
    def _get_fastapi_routers(self):
        routers = super()._get_fastapi_routers()
        if self.app == APP_NAME:
            # A router of this module rather than the shared portal one: a
            # database without this module, even in the same Odoo process,
            # does not serve the door code routes.
            return [*routers, access_code_router]
        return routers


access_code_router = APIRouter(tags=["customer portal"])
