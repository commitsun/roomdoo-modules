import re

from werkzeug.datastructures import Headers

from odoo import api, models
from odoo.http import request

# Whatever reads best in a text field: commas, spaces or one origin per line.
ORIGIN_SEPARATORS = re.compile(r"[\s,]+")
# Values that name no origin: none of them is ever taken as one.
NOT_ORIGINS = ("", "*", "null")


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    @api.model
    def _pms_api_rest_allowed_origins(self):
        """Origins whose pages may call the PMS APIs from a browser.

        ``roomdoo_app_url``, the web app, comes first, followed by the origins
        in ``roomdoo_app_extra_origins``, for other clients served from their
        own host. Every PMS API takes its list from here so that they never
        disagree on who may call them. Origins are compared exactly, so the
        trailing slash a stored URL often carries, and an origin never does, is
        dropped. ``*`` and ``null`` are never taken as origins: the first would
        let any site in, credentials included, and the second is what sandboxed
        pages and local files send.

        An empty list means no restriction: without ``roomdoo_app_url``, or
        with ``*`` or ``null`` in it, the APIs keep answering any origin
        without credentials, and the extra origins are ignored.
        """
        get_param = self.env["ir.config_parameter"].sudo().get_param
        app_url = (get_param("roomdoo_app_url") or "").strip().rstrip("/")
        if app_url in NOT_ORIGINS:
            return []
        origins = [app_url]
        extra_origins = get_param("roomdoo_app_extra_origins") or ""
        for origin in ORIGIN_SEPARATORS.split(extra_origins):
            origin = origin.rstrip("/")
            if origin not in NOT_ORIGINS and origin not in origins:
                origins.append(origin)
        return origins

    @classmethod
    def _pms_api_rest_cors_headers(cls):
        """The CORS headers that let the calling page read the answer.

        ``Access-Control-Allow-Origin`` holds a single origin, so a request
        coming from one of the allowed origins is answered with its own. Any
        other keeps getting ``roomdoo_app_url``, which its browser refuses, as
        it always did.
        """
        origins = request.env["ir.http"]._pms_api_rest_allowed_origins()
        if not origins:
            return []
        origin = request.httprequest.headers.get("Origin")
        if origin not in origins:
            origin = origins[0]
        return [
            ("Access-Control-Allow-Origin", origin),
            ("Access-Control-Allow-Credentials", "true"),
        ]

    @classmethod
    def _pms_api_rest_write_cors_headers(cls, headers, cors_headers):
        for key, value in cors_headers:
            headers.set(key, value)
        # The answer now depends on the origin of the request: a cache must
        # keep one per origin, on top of whatever it already varies on.
        vary = [
            value.strip()
            for value in ",".join(headers.getlist("Vary")).split(",")
            if value.strip()
        ]
        if not any(value.lower() in ("origin", "*") for value in vary):
            headers.set("Vary", ", ".join([*vary, "Origin"]))

    @classmethod
    def _handle_error(cls, exception):
        """Let the caller read the errors of the FastAPI apps.

        A browser only hands a cross-origin response to the page when the
        response itself says that origin may read it. Successful answers get
        that permission from the CORS middleware of the app, but error answers
        never pass through it: they are built here by Odoo, on purpose, so that
        a failure rolls the transaction back instead of being turned into a
        response inside the application.

        Without this, every error reached the browser stripped of that
        permission and was thrown away before the client could look at it: a
        wrong password could not be told apart from an unreachable server.

        Where this is heading: an error is meant to be raised and left alone,
        so that the failure rolls the transaction back by itself instead of
        every endpoint remembering to wrap its own writes, with the FastAPI
        dispatcher extended to render it as problem+json, the way
        ``extendable_fastapi`` already extends it. This belongs in that same
        dispatcher, next to the rendering.
        """
        response = super()._handle_error(exception)
        cls._pms_api_rest_authorise_error(response)
        return response

    @classmethod
    def _pms_api_rest_authorise_error(cls, response):
        # Only the errors of the FastAPI apps. Anything else, the backoffice
        # included, is served to its own origin and has no use for this. A
        # request that never matched a route keeps the default dispatcher, so
        # it is left out too: those are wrong URLs, not answers a client reads.
        if request.dispatcher.routing_type != "fastapi":
            return
        headers = cls._pms_api_rest_error_headers()
        if not headers:
            return
        if hasattr(response, "headers"):
            cls._pms_api_rest_write_cors_headers(response.headers, headers)
            return
        # A werkzeug exception is its own response and builds its headers when
        # it is asked for them, not before, so they have to be added there.
        build_headers = response.get_headers

        def get_headers(*args, **kwargs):
            built = Headers(build_headers(*args, **kwargs))
            cls._pms_api_rest_write_cors_headers(built, headers)
            return built.to_wsgi_list()

        response.get_headers = get_headers

    @classmethod
    def _pms_api_rest_error_headers(cls):
        try:
            return cls._pms_api_rest_cors_headers()
        except Exception:
            # Whatever is being reported may be the very thing that left the
            # cursor unusable. Answering without the permission beats failing
            # while trying to add it.
            return []
