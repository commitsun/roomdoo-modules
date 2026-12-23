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
        # The login never finished, so nothing set the language of the user:
        # it is read while the half open session still says who logged in.
        lang = self._pms_required_steps_lang()
        # Nothing here can take the steps: the half open session is dropped,
        # so that nothing is left waiting, and the person is told where to go.
        request.session.logout(keep_db=True)
        if lang:
            request.update_context(lang=lang)
        return request.make_response(
            _(
                "This account has pending steps: a new password or two-factor "
                "authentication. Log in to the app to complete them, then "
                "come back."
            ),
            headers=[("Content-Type", "text/plain; charset=utf-8")],
        )

    @staticmethod
    def _pms_required_steps_lang():
        """The language of the user of the half open session, if there is one."""
        pre_uid = request.session.get("pre_uid")
        if not pre_uid:
            return None
        return request.env["res.users"].sudo().browse(pre_uid).exists().lang
