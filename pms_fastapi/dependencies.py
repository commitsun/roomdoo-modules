import logging
from enum import Enum
from typing import Annotated

from fastapi import Depends, HTTPException, Query, Request, Response
from starlette.status import HTTP_401_UNAUTHORIZED

from odoo.api import Environment

from odoo.addons.auth_jwt.exceptions import (
    ConfigurationError,
    Unauthorized,
    UnauthorizedCompositeJwtError,
)
from odoo.addons.fastapi.dependencies import odoo_env
from odoo.addons.fastapi_auth_jwt import dependencies as fastapi_auth_jwt
from odoo.addons.fastapi_auth_jwt.dependencies import (
    AuthJwtOdooEnv,
    Payload,
    auth_jwt_default_validator_name,
    auth_jwt_http_header_authorization,
)

_logger = logging.getLogger(__name__)


def _get_jwt_payload(request, authorization_header, validator) -> Payload:
    """Read the payload as fastapi_auth_jwt does, except for the cookie of a
    validator that does not renew it: that cookie is the token the login
    handed out, signed with the key of the validator."""
    if (
        authorization_header is None
        and validator.cookie_enabled
        and not validator.renew_cookie_on_response
    ):
        cookie_token = request.cookies.get(validator.cookie_name)
        if cookie_token:
            return validator._decode(cookie_token)
    return fastapi_auth_jwt._get_jwt_payload(request, authorization_header, validator)


def _get_jwt_payload_and_validator(request, response, authorization_header, validator):
    """The one of fastapi_auth_jwt, which renews the cookie on every response,
    except when the validator says not to."""
    try:
        payload = None
        exceptions = {}
        while validator:
            try:
                payload = _get_jwt_payload(request, authorization_header, validator)
                break
            except Unauthorized as e:
                exceptions[validator.name] = e
                validator = validator.next_validator_id

        if not payload:
            if len(exceptions) == 1:
                raise list(exceptions.values())[0]
            raise UnauthorizedCompositeJwtError(exceptions)

        if validator.cookie_enabled and validator.renew_cookie_on_response:
            if not validator.cookie_name:
                _logger.info("Cookie name not set for validator %s", validator.name)
                raise ConfigurationError()
            response.set_cookie(
                key=validator.cookie_name,
                value=validator._encode(
                    payload,
                    secret=validator._get_jwt_cookie_secret(),
                    expire=validator.cookie_max_age,
                ),
                max_age=validator.cookie_max_age,
                path=validator.cookie_path or "/",
                secure=validator.cookie_secure,
                httponly=True,
            )

        return payload, validator
    except Unauthorized as e:
        raise HTTPException(status_code=HTTP_401_UNAUTHORIZED) from e


class PmsAuthJwtOdooEnv(AuthJwtOdooEnv):
    """``AuthJwtOdooEnv`` that honours ``renew_cookie_on_response``."""

    def __call__(
        self,
        request: Request,
        response: Response,
        authorization_header: Annotated[
            str | None,
            Depends(auth_jwt_http_header_authorization),
        ],
        default_validator_name: Annotated[
            str | None,
            Depends(auth_jwt_default_validator_name),
        ],
        env: Annotated[
            Environment,
            Depends(odoo_env),
        ],
    ) -> Environment:
        validator = fastapi_auth_jwt._get_auth_jwt_validator(
            self.validator_name or default_validator_name, env
        )
        payload, validator = _get_jwt_payload_and_validator(
            request, response, authorization_header, validator
        )
        uid = validator._get_and_check_uid(payload)
        return env(user=uid)


PublicEnv = Annotated[Environment, Depends(odoo_env)]
AuthenticatedEnv = Annotated[
    Environment, Depends(PmsAuthJwtOdooEnv(validator_name="api_pms"))
]


def create_order_dependency(
    field_enum: type[Enum],
    field_mapping: dict[str, str],
    default_fields: list[str] = None,
):
    """
    Create a specific ordering dependency for each endpoint
    """
    if default_fields is None:
        default_fields = [list(field_enum)[0].value]

    available_fields = [f.value for f in field_enum]

    example_desc = f"-{available_fields[0]}"
    if len(available_fields) > 1:
        example_desc += f",{available_fields[1]}"

    description = f"""Fields to sort the results by.

**Format:**
- Simple field: `{available_fields[0]}`
- Descending: `-{available_fields[0]}`
- Multiple fields: `{example_desc}`

**Available fields:**
{chr(10).join(f"- `{field}`" for field in available_fields)}

**Examples:**
- `{available_fields[0]}` - Sort by {available_fields[0]} ascending
- `-{available_fields[0]}` - Sort by {available_fields[0]} descending
- `{example_desc}` - Sort by {available_fields[0]} desc, \
    then {available_fields[1] if len(available_fields) > 1 else available_fields[0]} asc
    """

    def order_dependency(
        orderBy: Annotated[list[str], Query(description=description)] = default_fields,
    ) -> str:
        valid_fields = set(f.value for f in field_enum)
        result = []
        if len(orderBy) == 1 and "," in orderBy[0]:
            orderBy = [f.strip() for f in orderBy[0].split(",")]

        for field in orderBy:
            direction = "asc"
            if field.startswith("-"):
                direction = "desc"
                field = field[1:]

            if field not in valid_fields:
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid order field: {field}. "
                    f"Available fields: {', '.join(valid_fields)}",
                )

            odoo_field = field_mapping[field]
            result.append(f"{odoo_field} {direction}")

        return ", ".join(result)

    return order_dependency
