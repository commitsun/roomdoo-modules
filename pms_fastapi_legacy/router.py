import re

from fastapi import APIRouter

legacy_router = APIRouter()


def legacy_route(method, paths, response_model=None, router=legacy_router):
    """Register a route of the legacy PMS API on each of its paths.

    The paths are the ones base_rest built: the usage of the service followed
    by the path of the method. Odoo matched them whatever their trailing slash,
    so each one also answers with the slash toggled, left out of the
    documentation. The answer carries only the fields the service set, as the
    datamodels did. A module adding routes registers them on a router of
    its own, which it hands over in ``_get_pms_legacy_api_routers``.
    """

    def decorator(endpoint):
        for path in paths:
            toggled = path[:-1] if path.endswith("/") else path + "/"
            for variant, documented in ((path, True), (toggled, False)):
                router.add_api_route(
                    variant,
                    endpoint,
                    methods=[method],
                    response_model=response_model,
                    response_model_exclude_unset=True,
                    include_in_schema=documented,
                )
        return endpoint

    return decorator


_PARAM = re.compile(r"^\{\w+(:(\w+))?\}$")


def _werkzeug_order(route):
    """Sort key that tries the routes in the order werkzeug did.

    FastAPI takes the first route whose path matches, while werkzeug preferred,
    segment by segment, a literal part over an integer argument, and that over
    any other argument. ``/folios/external/{ref}`` has to be tried before
    ``/folios/{folio_id}/...`` for the same URL to land where it did.
    """
    key = []
    for segment in route.path.strip("/").split("/"):
        match = _PARAM.match(segment)
        if not match:
            key.append(0)
        elif match.group(2) == "int":
            key.append(1)
        else:
            key.append(2)
    return key


def sorted_legacy_router(routers):
    """One router with the routes of all of them, in the order werkzeug
    tried them."""
    router = APIRouter()
    routes = [route for each in routers for route in each.routes]
    router.routes.extend(sorted(routes, key=_werkzeug_order))
    return router
