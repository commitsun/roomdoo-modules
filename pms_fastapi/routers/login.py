import logging
import re
import secrets
from datetime import timedelta

from fastapi import Request, Response, status
from fastapi.responses import JSONResponse

from odoo import _, fields, models
from odoo.exceptions import AccessDenied

from odoo.addons.pms_api_rest.models.pms_api_password_policy import RULE_NOT_CURRENT
from odoo.addons.pms_api_rest.models.res_users import (
    ACCESS_STEP_PASSWORD,
    ACCESS_STEP_TWO_FACTOR,
)
from odoo.addons.pms_fastapi.dependencies import PublicEnv
from odoo.addons.pms_fastapi.models.fastapi_endpoint import pms_api_router
from odoo.addons.pms_fastapi.models.pms_access_challenge import (
    access_challenge_digest,
)
from odoo.addons.pms_fastapi.models.res_users import KEEP_STEPS_CONTEXT
from odoo.addons.pms_fastapi.schemas.pms_login import (
    PmsLoginInput,
    PmsMfaInput,
    PmsPasswordPolicy,
    PmsPasswordRenewalInput,
    PmsRequiredTwoFactorInput,
)
from odoo.addons.pms_fastapi.schemas.two_factor import TwoFactorSetup

_logger = logging.getLogger(__name__)

MFA_COOKIE = "mfa"
MFA_MAX_AGE = 5 * 60
MFA_MAX_ATTEMPTS = 5
DEVICE_COOKIE = "pms_td"
DEVICE_SCOPE = "api"
DEVICE_MAX_AGE = 90 * 86400
# The only second factor this API knows how to ask for.
SUPPORTED_MFA_TYPE = "totp"
# A login that owes the steps its account requires (see
# `res.users._pms_api_pending_access_steps`) keeps this cookie until they are
# taken. Longer than the code's: choosing a password takes a while.
STEPS_COOKIE = "pms_steps"
STEPS_MAX_AGE = 15 * 60
STEPS_MAX_ATTEMPTS = 5
# How the app names each step: by the type of the problem that asks for it.
ACCESS_STEP_TYPES = {
    ACCESS_STEP_PASSWORD: "/errors/password-change-required",
    ACCESS_STEP_TWO_FACTOR: "/errors/mfa-enrollment-required",
}

UNAUTHORIZED_RESPONSE = {
    "description": "Unauthorized",
    "content": {
        "application/problem+json": {
            "example": {
                "type": "/errors/invalid-credentials",
                "title": "Invalid credentials",
                "status": 401,
                "detail": "Wrong user or password.",
            }
        }
    },
}


@pms_api_router.post(
    "/login",
    status_code=204,
    responses={401: UNAUTHORIZED_RESPONSE, 204: {"model": None}},
    tags=["login"],
)
async def login(user: PmsLoginInput, request: Request, env: PublicEnv):
    """
    Starts a session.

    When the account is protected by a second factor the answer is
    `/errors/mfa-required` and the code has to be sent to `/login/mfa`, unless
    this device was remembered on a previous login.
    """
    endpoint = env["pms.fastapi.login.endpoint"]
    user_record = env["res.users"].sudo().search([("login", "=", user.username)])
    if not user_record:
        return endpoint._invalid_credentials_response()
    try:
        # A person is waiting on the other side, so a password is the expected
        # credential here; the second factor is asked for below.
        user_record.with_user(user_record)._check_credentials(
            user.password.get_secret_value(), {"interactive": True}
        )
    except AccessDenied:
        return endpoint._invalid_credentials_response()
    return endpoint._authenticated_response(
        user_record,
        request.cookies.get(DEVICE_COOKIE),
        password=user.password.get_secret_value(),
    )


@pms_api_router.post(
    "/login/mfa",
    status_code=204,
    responses={401: UNAUTHORIZED_RESPONSE, 204: {"model": None}},
    tags=["login"],
)
async def login_mfa(verification: PmsMfaInput, request: Request, env: PublicEnv):
    """
    Finishes a login that was answered with `/errors/mfa-required`.

    A wrong code can be tried again. Once the answer is
    `/errors/mfa-too-many-attempts` the whole login has to start over.
    """
    return env["pms.fastapi.login.endpoint"]._verification_response(
        request.cookies.get(MFA_COOKIE),
        verification.code,
        verification.remember,
        request.headers.get("user-agent"),
    )


@pms_api_router.post(
    "/logout",
    status_code=204,
    responses={204: {"model": None}},
    tags=["login"],
)
async def logout(request: Request, env: PublicEnv):
    """
    Ends the session.

    What holds the session is out of reach of any script on the client side,
    so dropping it has to happen here. The answer is the same whether there
    was a session or not, so that a client can always clean up after itself.
    A login still taking its required steps is closed as well.
    """
    return env["pms.fastapi.login.endpoint"]._get_logout_response(
        steps_token=request.cookies.get(STEPS_COOKIE)
    )


STEP_RESPONSES = {
    400: {
        "description": "The new password breaks the password policy",
        "content": {
            "application/problem+json": {
                "example": {
                    "type": "/errors/password-too-weak",
                    "title": "Password too weak",
                    "status": 400,
                    "detail": "The password does not follow the password policy.",
                    "unmetRules": ["letterCase"],
                }
            }
        },
    },
    401: {
        "description": "The next step, or a login to start over",
        "content": {
            "application/problem+json": {
                "example": {
                    "type": "/errors/mfa-enrollment-required",
                    "title": "Two-factor authentication required",
                    "status": 401,
                    "detail": "Set up an authentication app to go on.",
                    "pendingSteps": ["/errors/mfa-enrollment-required"],
                }
            }
        },
    },
}


@pms_api_router.post(
    "/login/password",
    status_code=204,
    responses={**STEP_RESPONSES, 204: {"model": None}},
    tags=["login"],
)
async def login_renew_password(
    renewal: PmsPasswordRenewalInput, request: Request, env: PublicEnv
):
    """
    Replaces the password of a login answered with
    `/errors/password-change-required`.

    The new password has to follow `GET /password-policy`: otherwise the answer
    is `/errors/password-too-weak`, or `/errors/password-reused` when it is
    the current one. The session opens when nothing else is pending; if
    something is, the answer names the next step.
    """
    return env["pms.fastapi.login.endpoint"]._renew_password_response(
        request.cookies.get(STEPS_COOKIE), renewal.newPassword.get_secret_value()
    )


@pms_api_router.get(
    "/login/two-factor",
    response_model=TwoFactorSetup,
    responses=STEP_RESPONSES,
    tags=["login"],
)
async def login_two_factor_offer(request: Request, env: PublicEnv):
    """
    Offers a second factor to a login answered with
    `/errors/mfa-enrollment-required`.

    As `GET /user/two-factor`, for an account that has no session yet.
    """
    return env["pms.fastapi.login.endpoint"]._required_two_factor_offer(
        request.cookies.get(STEPS_COOKIE)
    )


@pms_api_router.post(
    "/login/two-factor",
    status_code=204,
    responses={**STEP_RESPONSES, 204: {"model": None}},
    tags=["login"],
)
async def login_two_factor(
    activation: PmsRequiredTwoFactorInput, request: Request, env: PublicEnv
):
    """
    Turns on the second factor offered by `GET /login/two-factor`.

    The password was checked at the start of this login, so only the code is
    asked for. A wrong code can be tried again a few times. The session opens
    when nothing else is pending.
    """
    return env["pms.fastapi.login.endpoint"]._required_two_factor_activation(
        request.cookies.get(STEPS_COOKIE), activation.code
    )


@pms_api_router.get(
    "/password-policy",
    response_model=PmsPasswordPolicy,
    tags=["login"],
)
async def password_policy(env: PublicEnv):
    """
    The rules a new password has to follow, by code.

    Public: the page that resets a password asks for it without a session.
    """
    return PmsPasswordPolicy(**env["pms.api.password.policy"].sudo()._describe())


class PmsFastapiLoginEndpoint(models.AbstractModel):
    _name = "pms.fastapi.login.endpoint"
    _description = "login endpoint helper"

    def _invalid_credentials_response(self):
        return self._problem_response(
            "/errors/invalid-credentials",
            _("Invalid credentials"),
            _("Wrong user or password."),
        )

    def _problem_response(self, type_, title, detail):
        return JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            media_type="application/problem+json",
            content={
                "type": type_,
                "title": title,
                "status": status.HTTP_401_UNAUTHORIZED,
                "detail": detail,
            },
        )

    def _authenticated_response(self, user_record, device_token, password=None):
        """Either a session, or the demand for a second factor or for steps."""
        # Refused before any second factor is asked for, and with the answer of
        # a wrong password, so that nobody learns which accounts exist.
        if not user_record._pms_api_check_access():
            return self._invalid_credentials_response()
        # Judged now, the one moment the password is seen in clear, and carried
        # along until the steps are asked for.
        weak_password = user_record._pms_api_password_is_weak(password)
        mfa_type = user_record._mfa_type()
        if not mfa_type:
            return self._session_or_steps_response(user_record, weak_password)
        # A remembered device skips the code, never the steps.
        if device_token and self._is_remembered_device(user_record, device_token):
            return self._session_or_steps_response(user_record, weak_password)
        if mfa_type != SUPPORTED_MFA_TYPE:
            # Letting an account through because its second factor is one this
            # API cannot ask for would turn the protection into a hole.
            return self._problem_response(
                "/errors/mfa-required",
                _("Second factor required"),
                _("This account cannot be used from here."),
            )
        return self._demand_verification_response(user_record, weak_password)

    def _demand_verification_response(self, user_record, weak_password=False):
        token = secrets.token_urlsafe(32)
        self.env["pms.fastapi.mfa.challenge"].sudo().create(
            {
                "user_id": user_record.id,
                "token": token,
                "expire": fields.Datetime.now() + timedelta(seconds=MFA_MAX_AGE),
                "weak_password": weak_password,
            }
        )
        response = self._problem_response(
            "/errors/mfa-required",
            _("Second factor required"),
            _("Send the code shown by your authentication app."),
        )
        self._set_cookie(response, MFA_COOKIE, token, MFA_MAX_AGE)
        return response

    def _verification_response(self, token, code, remember, user_agent=None):
        challenge = self._open_challenge(token)
        if not challenge:
            return self._start_over_response()
        user_record = challenge.user_id
        try:
            with user_record._assert_can_auth(user=user_record.id):
                user_record._totp_check(int(re.sub(r"\s", "", code)))
        except (AccessDenied, ValueError):
            # Returned and not raised: the attempt has to survive the answer,
            # or a wrong code would cost the caller nothing.
            challenge.attempts += 1
            if challenge.attempts >= MFA_MAX_ATTEMPTS:
                challenge.unlink()
                return self._start_over_response()
            return self._problem_response(
                "/errors/mfa-invalid-code",
                _("Invalid code"),
                _("The code is not valid."),
            )
        weak_password = challenge.weak_password
        challenge.unlink()
        # The access may have been withdrawn while the code was being typed.
        if not user_record._pms_api_check_access():
            return self._invalid_credentials_response()
        response = self._session_or_steps_response(user_record, weak_password)
        # Only with the session: a new password in the steps would forget the
        # device at once, and the next login would ask for the code anyway.
        if remember and response.status_code == status.HTTP_204_NO_CONTENT:
            self._remember_device(user_record, response, user_agent)
        self._set_cookie(response, MFA_COOKIE, "", 0)
        return response

    def _session_or_steps_response(self, user_record, weak_password=False):
        """The session, unless the account still requires some steps."""
        steps = user_record._pms_api_pending_access_steps(weak_password=weak_password)
        if not steps:
            return self._get_login_response_with_cookies(user_record)
        token = secrets.token_urlsafe(32)
        self.env["pms.fastapi.access.challenge"].sudo().create(
            {
                "user_id": user_record.id,
                "token": access_challenge_digest(token),
                "expire": fields.Datetime.now() + timedelta(seconds=STEPS_MAX_AGE),
                "weak_password": weak_password,
            }
        )
        response = self._steps_response(steps)
        self._set_cookie(response, STEPS_COOKIE, token, STEPS_MAX_AGE)
        return response

    def _steps_response(self, steps):
        """The next step by its type, and every missing one in `pendingSteps`."""
        messages = {
            ACCESS_STEP_PASSWORD: (
                _("New password required"),
                _("Choose a new password to go on."),
            ),
            ACCESS_STEP_TWO_FACTOR: (
                _("Two-factor authentication required"),
                _("Set up an authentication app to go on."),
            ),
        }
        title, detail = messages[steps[0]]
        return JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            media_type="application/problem+json",
            content={
                "type": ACCESS_STEP_TYPES[steps[0]],
                "title": title,
                "status": status.HTTP_401_UNAUTHORIZED,
                "detail": detail,
                "pendingSteps": [ACCESS_STEP_TYPES[step] for step in steps],
            },
        )

    def _open_steps(self, token):
        return self.env["pms.fastapi.access.challenge"].sudo()._open(token)

    def _steps_expired_response(self):
        response = self._start_over_response()
        self._set_cookie(response, STEPS_COOKIE, "", 0)
        return response

    def _pending_steps(self, challenge):
        return challenge.user_id._pms_api_pending_access_steps(
            weak_password=challenge.weak_password
        )

    def _next_step_or_session_response(self, challenge):
        """What is still missing, or the session once nothing is."""
        steps = self._pending_steps(challenge)
        if steps:
            return self._steps_response(steps)
        user_record = challenge.user_id
        challenge.unlink()
        # The access may have been withdrawn while the steps were taken.
        if user_record._pms_api_check_access():
            response = self._get_login_response_with_cookies(user_record)
        else:
            response = self._invalid_credentials_response()
        self._set_cookie(response, STEPS_COOKIE, "", 0)
        return response

    def _out_of_order_response(self, challenge):
        """Asked for a step that is not the next one: the login starts over.

        Never the session, nor anything that reads as the step done: the app
        counts a step as taken on any answer it can go on from, the next step
        included. Starting over is the one answer it always follows, and the
        next login asks for whatever is still missing, or opens the session.
        """
        challenge.unlink()
        return self._steps_expired_response()

    def _renew_password_response(self, token, new_password):
        challenge = self._open_steps(token)
        if not challenge:
            return self._steps_expired_response()
        steps = self._pending_steps(challenge)
        if not steps or steps[0] != ACCESS_STEP_PASSWORD:
            return self._out_of_order_response(challenge)
        user_record = challenge.user_id
        unmet = self.env["pms.api.password.policy"]._unmet_rules(
            user_record, new_password
        )
        if set(unmet) - {RULE_NOT_CURRENT}:
            return self._password_rejected_response(
                "/errors/password-too-weak",
                _("Password too weak"),
                _("The password does not follow the password policy."),
                unmet,
            )
        if unmet:
            return self._password_rejected_response(
                "/errors/password-reused",
                _("Password reused"),
                _("The new password has to be different from the current one."),
                unmet,
            )
        # As any other change of password, it ends the other sessions of the
        # app, forgets the remembered devices and closes the other logins
        # still on their way in: only this one goes on.
        user_record.sudo().with_context(**{KEEP_STEPS_CONTEXT: challenge.ids}).write(
            {"password": new_password, "pms_api_renew_password": False}
        )
        _logger.info(
            "Password renewed in the required access steps for %s (id %s)",
            user_record.login,
            user_record.id,
        )
        challenge.weak_password = False
        return self._next_step_or_session_response(challenge)

    def _password_rejected_response(self, type_, title, detail, unmet):
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            media_type="application/problem+json",
            content={
                "type": type_,
                "title": title,
                "status": status.HTTP_400_BAD_REQUEST,
                "detail": detail,
                "unmetRules": unmet,
            },
        )

    def _required_two_factor_offer(self, token):
        challenge = self._open_steps(token)
        if not challenge:
            return self._steps_expired_response()
        user_record = challenge.user_id
        two_factor = self.env["pms.fastapi.two.factor.endpoint"]
        if user_record.totp_enabled:
            return two_factor._already_protected_response()
        steps = self._pending_steps(challenge)
        if not steps or steps[0] != ACCESS_STEP_TWO_FACTOR:
            return self._out_of_order_response(challenge)
        return two_factor._offer(user_record)

    def _required_two_factor_activation(self, token, code):
        challenge = self._open_steps(token)
        if not challenge:
            return self._steps_expired_response()
        user_record = challenge.user_id
        two_factor = self.env["pms.fastapi.two.factor.endpoint"]
        if user_record.totp_enabled:
            return two_factor._already_protected_response()
        steps = self._pending_steps(challenge)
        if not steps or steps[0] != ACCESS_STEP_TWO_FACTOR:
            return self._out_of_order_response(challenge)
        pending = (
            self.env["pms.fastapi.mfa.setup"]
            .sudo()
            .search(
                [
                    ("user_id", "=", user_record.id),
                    ("expire", ">", fields.Datetime.now()),
                ],
                limit=1,
            )
        )
        if not pending:
            return two_factor._offer_required_response()
        try:
            # As the user: auth_totp only lets an account set its own factor.
            # The other logins still on their way in are closed, this one goes
            # on.
            accepted = (
                user_record.with_user(user_record)
                .with_context(**{KEEP_STEPS_CONTEXT: challenge.ids})
                ._totp_try_setting(pending.secret, int(re.sub(r"\s", "", code)))
            )
        except ValueError:
            accepted = False
        if not accepted:
            # Returned and not raised: the attempt has to survive the answer,
            # or a wrong code would cost the caller nothing.
            challenge.attempts += 1
            if challenge.attempts >= STEPS_MAX_ATTEMPTS:
                challenge.unlink()
                return self._steps_expired_response()
            return self._problem_response(
                "/errors/mfa-invalid-code",
                _("Invalid code"),
                _("The code is not valid."),
            )
        pending.unlink()
        return self._next_step_or_session_response(challenge)

    def _start_over_response(self):
        return self._problem_response(
            "/errors/mfa-too-many-attempts",
            _("Verification no longer possible"),
            _("Log in again."),
        )

    def _open_challenge(self, token):
        Challenge = self.env["pms.fastapi.mfa.challenge"].sudo()
        if not token:
            return Challenge
        return Challenge.search(
            [("token", "=", token), ("expire", ">", fields.Datetime.now())], limit=1
        )

    def _is_remembered_device(self, user_record, token):
        return (
            self.env["auth_totp.device"]
            .sudo()
            ._check_credentials_for_uid(
                scope=DEVICE_SCOPE, key=token, uid=user_record.id
            )
        )

    def _remember_device(self, user_record, response, user_agent):
        # Generated as the user: the key belongs to whoever is logging in, not
        # to the account running the API.
        key = (
            self.env["auth_totp.device"]
            .with_user(user_record)
            .sudo()
            ._generate(DEVICE_SCOPE, self._device_name(user_agent))
        )
        self._set_cookie(response, DEVICE_COOKIE, key, DEVICE_MAX_AGE)

    def _device_name(self, user_agent):
        """What the user will read in the trusted devices list."""
        return (user_agent or _("Unknown device"))[:128]

    def _set_cookie(self, response, key, value, max_age):
        validator = (
            self.env["auth.jwt.validator"].sudo()._get_validator_by_name("api_pms")
        )
        response.set_cookie(
            key=key,
            value=value,
            max_age=max_age,
            path=validator.cookie_path or "/",
            secure=validator.cookie_secure,
            httponly=True,
            # The client always lives on a sibling host of this one, so the
            # cookie is first party and does not need the cross-site opt-in.
            samesite="Lax",
        )

    def _get_logout_response(self, steps_token=None):
        response = Response(status_code=status.HTTP_204_NO_CONTENT)
        self._drop_session_cookies(response)
        if steps_token:
            self._open_steps(steps_token).unlink()
            self._set_cookie(response, STEPS_COOKIE, "", 0)
        return response

    def _drop_session_cookies(self, response):
        """Dropped by the same attributes they were set with, or they survive."""
        validator = (
            self.env["auth.jwt.validator"].sudo()._get_validator_by_name("api_pms")
        )
        response.delete_cookie(
            key=validator.cookie_name,
            path=validator.cookie_path or "/",
            secure=validator.cookie_secure,
            httponly=True,
            samesite="Lax",
        )

    def _get_login_response_with_cookies(self, user_record):
        # Last stop for every way of getting a session, including those that
        # do not go through the login, such as refreshing it.
        if not user_record._pms_api_check_access():
            raise AccessDenied()
        # Nor while the account owes steps: they are asked for at login, and no
        # other way, such as refreshing an old session, may walk past them.
        if user_record._pms_api_pending_access_steps():
            raise AccessDenied()
        validator = (
            self.env["auth.jwt.validator"].sudo()._get_validator_by_name("api_pms")
        )
        assert len(validator) == 1
        payload = {
            "username": user_record.login,
        }
        token = validator._encode(
            payload,
            secret=validator.secret_key,
            expire=validator.cookie_max_age,
        )
        response = Response(status_code=status.HTTP_204_NO_CONTENT)
        self._set_cookie(
            response, validator.cookie_name, token, validator.cookie_max_age
        )
        return response
