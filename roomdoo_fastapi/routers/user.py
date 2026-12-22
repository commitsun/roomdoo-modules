import logging
from datetime import timedelta

from fastapi import HTTPException, Response, status

from odoo import fields, models
from odoo.exceptions import AccessDenied, UserError
from odoo.tools import email_normalize

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv, PublicEnv
from odoo.addons.pms_fastapi.models.fastapi_endpoint import pms_api_router
from odoo.addons.roomdoo_fastapi.schemas.user import (
    AvailabilityRuleField,
    ChangePasswordInput,
    ResetPasswordInput,
    UserEmailInput,
)

_logger = logging.getLogger(__name__)

# How long a password reset link stays valid.
RESET_PASSWORD_VALIDITY = timedelta(minutes=15)
# Reset mails a user can get within RESET_PASSWORD_WINDOW.
RESET_PASSWORD_MAX_MAILS = 5
RESET_PASSWORD_WINDOW = timedelta(hours=1)


@pms_api_router.get(
    "/user/availability-rule-fields",
    response_model=list[AvailabilityRuleField],
    tags=["user"],
)
async def get_availability_rule_fields(
    env: AuthenticatedEnv,
) -> list[AvailabilityRuleField]:
    """
    Get user availability rules fields for user interface.
    """
    user = env.user
    return [
        AvailabilityRuleField(name=rule.name)
        for rule in user.availability_rule_field_ids
    ]


@pms_api_router.patch(
    "/user/change-password",
    responses={
        401: {
            "description": "Unauthorized",
            "content": {"application/json": {"example": {"detail": "wrong user/pass"}}},
        },
        204: {"model": None},
    },
    tags=["user"],
)
async def change_password(
    password_item: ChangePasswordInput,
    env: AuthenticatedEnv,
):
    user = env.user
    old_password = password_item.oldPassword.get_secret_value()
    new_password = password_item.newPassword.get_secret_value()
    try:
        user._check_credentials(old_password, {"interactive": False})
    except AccessDenied as e:
        raise HTTPException(status_code=401, detail="Wrong user/password") from e

    user.change_password(old_password, new_password)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@pms_api_router.post(
    "/send-mail-reset-password",
    status_code=204,
    responses={
        204: {"model": None},
    },
    tags=["user"],
)
async def send_mail_reset_password(userEmail: UserEmailInput, env: PublicEnv):
    """
    Mails a password reset link to the user whose login is `email`, or else
    whose email address it is, in any letter case.

    The answer is always the same, whether a mail goes out or not, so that it
    tells nobody which accounts exist.
    """
    env["pms_api.user_router.helper"].new().request_password_reset(userEmail.email)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@pms_api_router.patch(
    "/reset-password",
    status_code=204,
    responses={
        401: {
            "description": "Unauthorized",
            "content": {"application/json": {"example": {"detail": "Invalid token"}}},
        },
        204: {"model": None},
    },
    tags=["user"],
)
async def reset_password(reset_pass_input: ResetPasswordInput, env: PublicEnv):
    """
    Sets a new password with the token of a reset link. The sessions the user
    had open can no longer be renewed.
    """
    helper = env["pms_api.user_router.helper"].new()
    try:
        helper.reset_password(
            reset_pass_input.resetToken.get_secret_value(),
            reset_pass_input.newPassword.get_secret_value(),
        )
    except UserError as e:
        raise HTTPException(
            status_code=401,
            detail="Invalid token",
        ) from e
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class RoomdooUserRouterHelper(models.AbstractModel):
    _inherit = "pms_api.user_router.helper"

    def request_password_reset(self, identifier):
        """Mail a reset link to the user ``identifier`` stands for, if any."""
        app_url = self._reset_password_app_url()
        if not (self._password_reset_enabled() and app_url):
            return
        user = self._password_reset_user(identifier)
        if not user:
            return
        if self._reset_password_limit_reached(user):
            _logger.info("Password reset mail limit reached for user id %s", user.id)
            return
        self._count_reset_password_mail(user)
        self._send_reset_password_mail(user, app_url)

    def reset_password(self, token, password):
        """Set ``password`` for the user of the reset ``token``.

        Its refresh tokens go, so that a session opened by whoever knew the
        old password cannot be renewed.
        """
        users = self.env["res.users"].sudo()
        login, _password = users.signup({"password": password}, token)
        users.search(users._get_login_domain(login)).invalidate_all_refresh_tokens()

    def _password_reset_enabled(self):
        """Whether the database lets users reset their password, which Odoo's
        own reset asks too."""
        get_param = self.env["ir.config_parameter"].sudo().get_param
        return get_param("auth_signup.reset_password") == "True"

    def _reset_password_app_url(self):
        """Origin of the front, where the reset link points; None without one.

        The parameter ships as the literal ``False`` until it is filled in,
        and a link built from it would lead nowhere.
        """
        get_param = self.env["ir.config_parameter"].sudo().get_param
        app_url = (get_param("roomdoo_app_url") or "").strip().rstrip("/")
        if app_url.lower().startswith(("http://", "https://")):
            return app_url
        _logger.warning("No password reset mail: roomdoo_app_url is not a URL")
        return None

    def _password_reset_user(self, identifier):
        """The one user ``identifier`` stands for, found as Odoo's own reset does.

        The login must match exactly; failing that, the email, compared as
        Odoo compares addresses. Nobody when several users match, nor an
        administrator, nor a user kept out of the PMS APIs.
        """
        users = self.env["res.users"].sudo()
        found = users.search(users._get_login_domain(identifier))
        if not found:
            email = email_normalize(identifier)
            if email:
                found = users.search([("email_normalized", "=", email)])
        if not found:
            return users
        if len(found) > 1:
            _logger.info("No password reset mail: users %s share an email", found.ids)
            return users
        if found._is_system():
            _logger.info("No password reset mail for administrator id %s", found.id)
            return users
        if not found._pms_api_check_access():
            return users
        return found

    def _reset_password_window_open(self, user):
        """Whether the window of the reset mail limit of ``user`` is running."""
        start = user.reset_password_window_start
        return bool(start) and start > fields.Datetime.now() - RESET_PASSWORD_WINDOW

    def _reset_password_limit_reached(self, user):
        return (
            self._reset_password_window_open(user)
            and user.reset_password_mail_count >= RESET_PASSWORD_MAX_MAILS
        )

    def _count_reset_password_mail(self, user):
        if self._reset_password_window_open(user):
            user.reset_password_mail_count += 1
        else:
            user.write(
                {
                    "reset_password_window_start": fields.Datetime.now(),
                    "reset_password_mail_count": 1,
                }
            )

    def _send_reset_password_mail(self, user, app_url):
        """Queue a mail with a new link, which voids the one sent before.

        It is not sent from here: an answer that waited for the mail server
        would take longer when the account exists. The mail queue is woken up
        instead, so the mail still goes out at once.
        """
        expiration = fields.Datetime.now() + RESET_PASSWORD_VALIDITY
        user.partner_id.signup_prepare(signup_type="reset", expiration=expiration)
        template = self.env.ref("pms_api_rest.pms_reset_password_email").sudo()
        template.with_context(
            app_url=app_url,
            reset_password_minutes=RESET_PASSWORD_VALIDITY // timedelta(minutes=1),
        ).send_mail(user.id)
        self.env.ref("mail.ir_cron_mail_scheduler_action").sudo()._trigger()
