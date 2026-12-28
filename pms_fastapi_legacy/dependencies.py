import json
from typing import Annotated

import pyquerystring
from fastapi import Depends, Request
from pydantic import ValidationError
from werkzeug.exceptions import BadRequest

from odoo.api import Environment
from odoo.exceptions import UserError

from odoo.addons.fastapi.dependencies import odoo_env

from .schemas.base import INPUT_CONTEXT

# The texts marshmallow gave for the errors pydantic tells by type.
_MESSAGES = {
    "missing": "Missing data for required field.",
    "string_type": "Not a valid string.",
    "bool_type": "Not a valid boolean.",
    "bool_parsing": "Not a valid boolean.",
    "list_type": "Not a valid list.",
    "dict_type": "Not a valid mapping type.",
    "model_type": "Invalid input type.",
    "model_attributes_type": "Invalid input type.",
}


def _message(detail):
    if detail["type"] == "value_error":
        return str(detail["ctx"]["error"])
    if detail["type"] != "missing" and detail.get("input") is None:
        return "Field may not be null."
    return _MESSAGES.get(detail["type"], detail["msg"])


def _error_messages(error):
    """The errors of a validation as marshmallow listed them: by field, and
    nested by position and field for lists and nested models."""
    messages = {}
    for detail in error.errors():
        *path, last = detail["loc"] or ("_schema",)
        node = messages
        for part in path:
            node = node.setdefault(part, {})
        texts = node.setdefault(last, [])
        if _message(detail) not in texts:
            texts.append(_message(detail))
    return messages


def legacy_input(model):
    """Dependency that reads the input of a route as base_rest did.

    The arguments of the path come first. A JSON body is added to them, and
    without one the query string, read with nested keys and ``key[]`` lists.
    A multipart body is left to the service. Fields the model does not know
    are left out, and a value the model refuses is a bad request.
    """

    async def dependency(
        request: Request, env: Annotated[Environment, Depends(odoo_env)]
    ):
        params = dict(request.path_params)
        content_type = request.headers.get("content-type", "")
        mimetype = content_type.split(";", 1)[0].strip().lower()
        if mimetype == "application/json":
            body = await request.body()
            if body:
                try:
                    params.update(json.loads(body))
                except ValueError as e:
                    raise BadRequest(f"Invalid JSON data: {e}") from e
        elif mimetype != "multipart/form-data":
            params.update(pyquerystring.parse(request.url.query))
        try:
            return model.model_validate(params, context={INPUT_CONTEXT: True})
        except ValidationError as e:
            raise UserError(env._("BadRequest %s") % _error_messages(e)) from e

    return dependency
