# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""The clients of this API were written against base_rest, so its routes still
read a request, write the answer and report an error the way base_rest did,
and a URL still lands on the route werkzeug picked for it.
"""

import asyncio
import json
import time
from unittest.mock import patch

import jwt
from fastapi import APIRouter
from pydantic import TypeAdapter
from pydantic import ValidationError as PydanticValidationError
from starlette.requests import Request
from werkzeug.exceptions import BadRequest, Conflict

from odoo.exceptions import AccessError, MissingError, UserError, ValidationError
from odoo.tests import HttpCase, TransactionCase, tagged
from odoo.tools import mute_logger

from ..dependencies import legacy_input
from ..router import legacy_route, sorted_legacy_router
from ..schemas.pms_amenity import PmsAmenitySearchParam
from ..schemas.pms_pricelist_item import PmsPricelistItemsInfo
from ..schemas.pms_search_param import PmsSearchParam
from ..schemas.res_country import PmsResCountriesInfo
from .common import LegacySchemasMixin

COUNTRY_SERVICE = "res.country.service"


def _request(method="GET", path_params=None, query="", body=b"", content_type=None):
    headers = [(b"content-type", content_type.encode())] if content_type else []
    scope = {
        "type": "http",
        "method": method,
        "path": "/",
        "query_string": query.encode(),
        "headers": headers,
        "path_params": path_params or {},
    }

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(scope, receive)


async def _endpoint():
    return None


@tagged("post_install", "-at_install")
class TestLegacyInput(LegacySchemasMixin, TransactionCase):
    def _read(self, model, **request):
        return asyncio.run(legacy_input(model)(_request(**request), self.env))

    def _refusal(self, model, **request):
        with self.assertRaises(UserError) as error:
            self._read(model, **request)
        return error.exception.args[0]

    def _json(self, payload):
        return {
            "method": "POST",
            "body": json.dumps(payload).encode(),
            "content_type": "application/json",
        }

    def test_the_query_string_carries_lists_and_texts_are_cast(self):
        params = self._read(
            PmsSearchParam,
            query="pmsPropertyId=7&pmsPropertyIds[]=1&pmsPropertyIds[]=2",
        )

        self.assertEqual(params.pmsPropertyId, 7)
        self.assertEqual(params.pmsPropertyIds, [1, 2])

    def test_a_json_body_is_read_on_top_of_the_path(self):
        params = self._read(
            PmsSearchParam,
            path_params={"pmsPropertyId": 3},
            query="ids[]=9",
            **self._json({"ids": [4]}),
        )

        self.assertEqual(params.pmsPropertyId, 3)
        # With a JSON body the query string is not read
        self.assertEqual(params.ids, [4])

    def test_fields_the_route_does_not_know_are_left_out(self):
        params = self._read(PmsAmenitySearchParam, query="pmsPropertyId=1&unknown=1")

        self.assertEqual(params.model_dump(exclude_unset=True), {"pmsPropertyId": 1})

    def test_a_multipart_body_is_left_to_the_service(self):
        params = self._read(
            PmsSearchParam,
            method="POST",
            query="pmsPropertyId=1",
            content_type="multipart/form-data; boundary=x",
        )

        self.assertEqual(params.model_dump(exclude_unset=True), {})

    def test_a_body_that_is_not_json_is_a_bad_request(self):
        with self.assertRaises(BadRequest) as error:
            self._read(
                PmsSearchParam,
                method="POST",
                body=b"{",
                content_type="application/json",
            )

        self.assertIn("Invalid JSON data", error.exception.description)

    def test_refused_values_are_listed_by_field_as_marshmallow_did(self):
        cases = (
            ({"query": "pmsPropertyId=abc"}, "Not a valid integer."),
            ({"query": "name=x"}, "Missing data for required field."),
            (self._json({"pmsPropertyId": None}), "Field may not be null."),
        )
        for request, message in cases:
            with self.subTest(message=message):
                self.assertEqual(
                    self._refusal(PmsAmenitySearchParam, **request),
                    f"BadRequest {{'pmsPropertyId': [{message!r}]}}",
                )

    def test_a_value_refused_inside_a_list_is_listed_by_its_position(self):
        payload = {"pricelistItems": [{"price": 5}, {"price": "x"}]}

        self.assertEqual(
            self._refusal(PmsPricelistItemsInfo, **self._json(payload)),
            "BadRequest {'pricelistItems': {1: {'price': ['Not a valid number.']}}}",
        )


@tagged("post_install", "-at_install")
class TestLegacyRoutes(TransactionCase):
    def _paths(self, router):
        return [route.path for route in router.routes]

    def test_each_path_also_answers_with_its_trailing_slash_toggled(self):
        router = APIRouter()
        legacy_route("GET", ["/things/", "/things/{thing_id:int}"], router=router)(
            _endpoint
        )

        self.assertEqual(
            [(route.path, route.include_in_schema) for route in router.routes],
            [
                ("/things/", True),
                ("/things", False),
                ("/things/{thing_id:int}", True),
                ("/things/{thing_id:int}/", False),
            ],
        )

    def test_routes_are_tried_in_the_order_werkzeug_tried_them(self):
        """Segment by segment, a literal part first, then an integer argument
        and then any other argument."""
        router = APIRouter()
        for path in ("/folios/{ref}", "/folios/{folio_id:int}", "/folios/external"):
            legacy_route("GET", [path], router=router)(_endpoint)

        self.assertEqual(
            self._paths(sorted_legacy_router([router])),
            [
                "/folios/external",
                "/folios/external/",
                "/folios/{folio_id:int}",
                "/folios/{folio_id:int}/",
                "/folios/{ref}",
                "/folios/{ref}/",
            ],
        )

    def test_a_module_adds_its_routes_to_the_legacy_app(self):
        extra = APIRouter()
        legacy_route("GET", ["/amenities/extra"], router=extra)(_endpoint)
        endpoint = self.env.ref("pms_fastapi_legacy.fastapi_endpoint")
        Endpoint = type(endpoint)
        own_routers = Endpoint._get_pms_legacy_api_routers

        with patch.object(
            Endpoint,
            "_get_pms_legacy_api_routers",
            lambda self: own_routers(self) + [extra],
        ):
            (router,) = endpoint._get_fastapi_routers()

        paths = self._paths(router)
        self.assertLess(
            paths.index("/amenities/extra"), paths.index("/amenities/{amenity_id:int}")
        )
        self.assertIn("/countries/", paths)


@tagged("post_install", "-at_install")
class TestLegacyAnswers(HttpCase):
    def setUp(self):
        super().setUp()
        # A request without a session only reaches a database when the server
        # has a single one.
        self.authenticate(None, None)

    def _countries(self, error=None, answer=None):
        """Call a public route whose service fails with the error given, or
        answers what the function given builds: schemas are built for a
        request, so they can only be built inside it."""

        def get_countries(service):
            if error:
                raise error
            return answer()

        with patch.object(
            type(self.env[COUNTRY_SERVICE]), "get_countries", get_countries
        ):
            return self.url_open("/api/countries")

    def _token(self):
        validator = (
            self.env["auth.jwt.validator"].sudo()._get_validator_by_name("api_pms")
        )
        return jwt.encode(
            {
                "aud": "api_pms",
                "iss": "pms",
                "exp": int(time.time()) + 600,
                "username": "admin",
            },
            key=validator.secret_key,
            algorithm=validator.secret_algorithm,
        )

    @mute_logger("odoo.http")
    def test_an_error_for_the_caller_to_fix_says_what_it_is(self):
        # As the werkzeug of base_rest wrote it: in a paragraph, escaped by the
        # standard library, which writes quotes as other entities than the
        # werkzeug of this version.
        message = 'It\'s "not" <here> & now\nsecond line'
        description = (
            "<p>It&#x27;s &quot;not&quot; &lt;here&gt; &amp; now<br>second line</p>"
        )
        cases = (
            (MissingError(message), 404, "Not Found"),
            (AccessError(message), 403, "Forbidden"),
            (UserError(message), 400, "Bad Request"),
            (ValidationError(message), 400, "Bad Request"),
            (Conflict(message), 409, "Conflict"),
        )
        for error, code, name in cases:
            with self.subTest(error=type(error).__name__):
                response = self._countries(error=error)

                self.assertEqual(response.status_code, code)
                self.assertEqual(
                    response.json(),
                    {"code": code, "name": name, "description": description},
                )

    @mute_logger("odoo.http")
    def test_any_other_error_tells_nothing(self):
        # A schema the service could not build is a bug of the service, not
        # one of the values sent.
        try:
            TypeAdapter(int).validate_python("x")
        except PydanticValidationError as error:
            invalid_schema = error
        for error in (RuntimeError("internal detail"), invalid_schema):
            with self.subTest(error=type(error).__name__):
                response = self._countries(error=error)

                self.assertEqual(response.status_code, 500)
                self.assertEqual(
                    response.json(), {"code": 500, "name": "Internal Server Error"}
                )

    @mute_logger("odoo.http")
    def test_an_error_carries_what_the_service_attached_to_it(self):
        error = UserError("Not like this")
        error.rest_json_info = {"errorCode": "SOMETHING"}

        response = self._countries(error=error)

        self.assertEqual(response.json()["errorCode"], "SOMETHING")

    @mute_logger("odoo.http")
    def test_a_refused_input_is_a_bad_request_that_says_why(self):
        response = self.url_open(
            "/api/amenities/?pmsPropertyId=abc",
            headers={"Authorization": f"Bearer {self._token()}"},
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json(),
            {
                "code": 400,
                "name": "Bad Request",
                "description": "<p>BadRequest {&#x27;pmsPropertyId&#x27;: "
                "[&#x27;Not a valid integer.&#x27;]}</p>",
            },
        )

    @mute_logger("odoo.http")
    def test_a_route_for_users_refuses_a_call_without_a_token(self):
        response = self.url_open("/api/amenities/?pmsPropertyId=1")

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["name"], "Unauthorized")

    def test_an_answer_carries_only_the_fields_the_service_set(self):
        response = self._countries(
            answer=lambda: [
                PmsResCountriesInfo(id=1, name="Nowhere"),
                PmsResCountriesInfo(id=2, name="Elsewhere", code=None),
            ]
        )

        self.assertEqual(
            response.json(),
            [
                {"id": 1, "name": "Nowhere"},
                {"id": 2, "name": "Elsewhere", "code": None},
            ],
        )

    def test_a_path_answers_with_and_without_its_trailing_slash(self):
        for path in ("/api/countries", "/api/countries/"):
            with self.subTest(path=path):
                self.assertEqual(self.url_open(path).status_code, 200)

    @mute_logger("odoo.http")
    def test_a_url_that_matches_no_route_is_a_404_of_this_api(self):
        # Integer arguments take digits only, as werkzeug's did
        for path in ("/api/nowhere", "/api/countries/abc/country-states"):
            with self.subTest(path=path):
                response = self.url_open(path)

                self.assertEqual(response.status_code, 404)
                self.assertEqual(response.json()["name"], "Not Found")
