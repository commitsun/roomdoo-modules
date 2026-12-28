import html
import json
from http import HTTPStatus

from fastapi.exceptions import RequestValidationError
from jwt.exceptions import ExpiredSignatureError
from markupsafe import escape
from pydantic import ValidationError as PydanticValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from werkzeug.exceptions import (
    BadRequest,
    Forbidden,
    HTTPException,
    InternalServerError,
    NotFound,
    Unauthorized,
    default_exceptions,
)

from odoo import models
from odoo.exceptions import (
    AccessDenied,
    AccessError,
    MissingError,
    UserError,
    ValidationError,
)
from odoo.http import request


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    @classmethod
    def _handle_error(cls, exception):
        """Answer the errors of the legacy PMS API as base_rest did.

        Its clients read a JSON with the HTTP code, its name and, for the
        errors that are theirs to fix, a description: an object that is
        missing is a 404, one that may not be touched a 403, a refused value
        a 400 and anything else a 500 that tells nothing.
        """
        if not cls._pms_legacy_api_request():
            return super()._handle_error(exception)
        error, with_description = cls._pms_legacy_api_error(exception)
        body = {"code": error.code, "name": str(escape(error.name))}
        if with_description:
            body["description"] = cls._pms_legacy_api_description(error)
        body.update(getattr(exception, "rest_json_info", None) or {})
        response = request.make_response(
            json.dumps(body),
            headers=[("Content-Type", "application/json")],
            status=error.code,
        )
        cls._pms_api_rest_authorise_error(response)
        return response

    @classmethod
    def _pms_legacy_api_description(cls, error):
        """The description of the error as the werkzeug of base_rest wrote
        it: escaped by the standard library, quotes included, with its line
        breaks as HTML breaks, in a paragraph. The werkzeug of this version
        escapes the quotes with other entities."""
        description = "" if error.description is None else str(error.description)
        description = html.escape(description).replace("\n", "<br>")
        return f"<p>{description}</p>"

    @classmethod
    def _pms_legacy_api_request(cls):
        return request.dispatcher.routing_type == "fastapi" and request.env[
            "fastapi.endpoint"
        ]._pms_legacy_api_serves(request.httprequest.path)

    @classmethod
    def _pms_legacy_api_error(cls, exception):
        """The werkzeug error base_rest answered for the exception, and whether
        its description went with it."""
        if isinstance(exception, ExpiredSignatureError):
            return Unauthorized(str(exception)), False
        if isinstance(exception, MissingError):
            return NotFound(str(exception)), True
        if isinstance(exception, (AccessError, AccessDenied)):
            return Forbidden(str(exception)), True
        # A schema the service could not build is a bug of the service, as a
        # datamodel it could not build was: not one of the values sent.
        if isinstance(exception, PydanticValidationError):
            return InternalServerError(), False
        if isinstance(exception, (UserError, ValidationError, ValueError)):
            return BadRequest(exception.args[0]), True
        if isinstance(exception, RequestValidationError):
            return BadRequest(f"BadRequest {exception.errors()}"), True
        if isinstance(exception, HTTPException):
            return exception, True
        if isinstance(exception, StarletteHTTPException):
            error_class = default_exceptions.get(
                exception.status_code, InternalServerError
            )
            # A bare status name is FastAPI having nothing to add: werkzeug
            # then tells its own description, as it did for those errors.
            if exception.detail == HTTPStatus(exception.status_code).phrase:
                return error_class(), True
            return error_class(exception.detail), True
        return InternalServerError(), False
