from fastapi import HTTPException, Response, status

from odoo.exceptions import AccessDenied, UserError

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv, PublicEnv
from odoo.addons.pms_fastapi.models.fastapi_endpoint import pms_api_router
from odoo.addons.roomdoo_fastapi.schemas.user import (
    AvailabilityRuleField,
    ChangePasswordInput,
    ResetPasswordInput,
    UserEmailInput,
)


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
        user._check_credentials(
            {"login": user.login, "password": old_password, "type": "password"},
            {"interactive": False},
        )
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
    user = env["res.users"].sudo().search([("email", "=", userEmail.email)])
    if user:
        template_id = env.ref("roomdoo_fastapi.reset_password_email").id
        template = env["mail.template"].sudo().browse(template_id)
        partner = user.partner_id.sudo()
        partner.signup_prepare(signup_type="reset")
        # In hours: the 15 minutes the mail announces
        reset_token = partner._generate_signup_token(expiration=0.25)
        app_url = env["ir.config_parameter"].sudo().get_param("roomdoo_app_url")
        template.with_context(app_url=app_url, reset_token=reset_token).send_mail(
            user.id, force_send=True
        )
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
    password = reset_pass_input.newPassword.get_secret_value()
    reset_token = reset_pass_input.resetToken.get_secret_value()
    values = {
        "password": password,
    }
    try:
        env["res.users"].sudo().signup(values, reset_token)
    except UserError as e:
        raise HTTPException(
            status_code=401,
            detail="Invalid token",
        ) from e
    return Response(status_code=status.HTTP_204_NO_CONTENT)
