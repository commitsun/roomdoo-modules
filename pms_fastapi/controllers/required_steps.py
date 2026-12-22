from odoo import _, http
from odoo.http import request


class PmsRequiredAccessSteps(http.Controller):
    @http.route(
        "/web/login/pms_required_steps",
        type="http",
        auth="public",
        methods=["GET"],
        sitemap=False,
    )
    def pms_required_steps(self, **kwargs):
        # Nothing here can take the steps: the half open session is dropped,
        # so that nothing is left waiting, and the person is told where to go.
        request.session.logout(keep_db=True)
        return request.make_response(
            _(
                "This account has pending steps: a new password or two-factor "
                "authentication. Log in to the app to complete them, then "
                "come back."
            ),
            headers=[("Content-Type", "text/plain; charset=utf-8")],
        )
