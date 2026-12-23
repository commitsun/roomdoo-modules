# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""Keep portal users out of the RPC of the back office.

The ``/web/dataset/*`` routes call any public method of any model for any
logged in user. The back office needs that, and it is for internal users only:
Odoo sends a portal user to ``/my`` instead. The portal and website pages call
a handful of methods through these routes, listed below. Any other call made by
a portal user comes from somebody calling the routes by hand, who can read
contacts, folios and guests in bulk, without pages, hints or quota, and write
or delete contacts.

What happens to such a call depends on a system parameter, read on every call
so that it changes without a restart:

- ``off``: nothing, as before;
- ``log``, also when it is unset or unknown: the call is served and logged;
- ``enforce``: the call is logged and refused.

Internal users are never affected.
"""
import logging

from odoo import http
from odoo.exceptions import AccessDenied
from odoo.http import request

from odoo.addons.web.controllers import dataset

_logger = logging.getLogger(__name__)

PARAM_PORTAL_RPC_MODE = "pms_api_rest.portal_rpc_mode"
# Extra "model/method" pairs, separated by commas, for a portal page found in
# the log that the list below misses.
PARAM_PORTAL_RPC_ALLOW = "pms_api_rest.portal_rpc_allow"
PORTAL_RPC_MODES = ("off", "log", "enforce")
DEFAULT_PORTAL_RPC_MODE = "log"

# The calls that the portal and website pages of Odoo 16 make through these
# routes for a logged in portal user.
PORTAL_RPC_ALLOWED = frozenset(
    {
        # Group checks of the frontend session.
        ("res.users", "has_group"),
        # Templates rendered by the legacy frontend.
        ("ir.ui.view", "render_public_asset"),
        # API keys, in /my/security.
        ("res.users", "api_key_wizard"),
        ("res.users.apikeys.description", "create"),
        ("res.users.apikeys.description", "make_key"),
        ("res.users.apikeys", "remove"),
        # The password check that comes before changing any security setting.
        ("res.users.identitycheck", "write"),
        ("res.users.identitycheck", "run_check"),
        # Two-factor authentication, in /my/security.
        ("res.users", "action_totp_enable_wizard"),
        ("res.users", "action_totp_disable"),
        ("res.users", "revoke_all_devices"),
        ("auth_totp.wizard", "read"),
        ("auth_totp.wizard", "write"),
        ("auth_totp.wizard", "enable"),
        ("auth_totp.device", "remove"),
        # Saved payment methods.
        ("payment.token", "get_linked_records_info"),
    }
)


def _portal_rpc_mode(params):
    mode = (params.get_param(PARAM_PORTAL_RPC_MODE) or DEFAULT_PORTAL_RPC_MODE).strip()
    mode = mode.lower()
    return mode if mode in PORTAL_RPC_MODES else DEFAULT_PORTAL_RPC_MODE


def _portal_rpc_allowed(params, model, method):
    # Anything else is no model or method, and Odoo turns it down by itself.
    if not isinstance(model, str) or not isinstance(method, str):
        return False
    if (model, method) in PORTAL_RPC_ALLOWED:
        return True
    extra = params.get_param(PARAM_PORTAL_RPC_ALLOW) or ""
    return f"{model}/{method}" in {pair.strip() for pair in extra.split(",")}


def portal_rpc_check(model, method):
    """Log, and refuse when enforced, a back office call of a portal user.

    ``model`` and ``method`` are those of the request body: the path of
    ``/web/dataset/call_kw/<path>`` is only a label and can say anything.
    """
    user = request.env.user
    if not user.share:
        return
    params = request.env["ir.config_parameter"].sudo()
    mode = _portal_rpc_mode(params)
    if mode == "off" or _portal_rpc_allowed(params, model, method):
        return
    enforce = mode == "enforce"
    # %r keeps a crafted model or method from writing lines of its own.
    _logger.warning(
        "Portal RPC %s: uid=%s model=%r method=%r ip=%s",
        "refused" if enforce else "would be refused",
        user.id,
        model,
        method,
        request.httprequest.remote_addr,
    )
    if enforce:
        raise AccessDenied()


class DataSet(dataset.DataSet):
    # /web/dataset/call_kw, /web/dataset/call_kw/<path>, /web/dataset/call and
    # /web/dataset/call_button all go through here.
    def _call_kw(self, model, method, args, kwargs):
        portal_rpc_check(model, method)
        return super()._call_kw(model, method, args, kwargs)

    @http.route()
    def search_read(
        self, model, fields=False, offset=0, limit=False, domain=None, sort=None
    ):
        portal_rpc_check(model, "web_search_read")
        return super().search_read(
            model, fields=fields, offset=offset, limit=limit, domain=domain, sort=sort
        )

    @http.route()
    def load(self, model, id, fields):  # pylint: disable=redefined-builtin
        portal_rpc_check(model, "read")
        return super().load(model, id, fields)

    @http.route()
    def resequence(self, model, ids, field="sequence", offset=0):
        portal_rpc_check(model, "resequence")
        return super().resequence(model, ids, field=field, offset=offset)
