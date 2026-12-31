import base64
import os
import tempfile
from typing import Annotated

import werkzeug.exceptions
from fastapi import Depends

from odoo import _, api, models
from odoo.exceptions import AccessDenied, AccessError, MissingError

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv

from ..dependencies import legacy_input
from ..pms_api_rest_utils import url_image_pms_api_rest
from ..router import legacy_route
from ..schemas.pms_user import (
    PmsApiRestUserInput,
    PmsApiRestUserLoginOutput,
    PmsApiRestUserOutput,
)

SERVICE = "pms.user.service"


@legacy_route("GET", ["/users/current"], response_model=PmsApiRestUserOutput)
async def get_current_user(env: AuthenticatedEnv):
    return env[SERVICE].get_current_user()


@legacy_route("GET", ["/users/{user_id:int}"], response_model=PmsApiRestUserOutput)
async def get_user(env: AuthenticatedEnv, user_id: int):
    return env[SERVICE].get_user(user_id)


@legacy_route("PATCH", ["/users/p/{user_id:int}"])
async def write_user(
    env: AuthenticatedEnv,
    user_id: int,
    input_data: Annotated[
        PmsApiRestUserOutput, Depends(legacy_input(PmsApiRestUserOutput))
    ],
):
    return env[SERVICE].write_user(user_id, input_data)


@legacy_route(
    "PATCH",
    ["/users/p/{user_id:int}/change-password"],
    response_model=PmsApiRestUserLoginOutput,
)
async def change_password(
    env: AuthenticatedEnv,
    user_id: int,
    input_data: Annotated[
        PmsApiRestUserInput, Depends(legacy_input(PmsApiRestUserInput))
    ],
):
    return env[SERVICE].change_password(user_id, input_data)


class PmsRoomTypeClassService(models.AbstractModel):
    _name = "pms.user.service"
    _description = "Legacy PMS API service: users"

    @api.private
    def get_current_user(self):
        """Profile of the authenticated user, without any credential.

        Same payload as the login response minus the token and its expiry, so a
        client that authenticates elsewhere can still obtain the data the login
        used to carry along with it.
        """
        user = self.env.user.sudo()
        return PmsApiRestUserOutput(
            userId=user.id,
            userName=user.name,
            userFirstName=user.firstname or None,
            userEmail=user.email or None,
            userPhone=user.phone or None,
            defaultPropertyId=user.pms_property_id.id,
            defaultPropertyName=user.pms_property_id.name,
            userImageBase64=user.partner_id.image_1024
            if user.partner_id.image_1024
            else None,
            userImageUrl=url_image_pms_api_rest(
                "res.partner", user.partner_id.id, "image_1024"
            ),
            availabilityRuleFields=user.availability_rule_field_ids.mapped("name"),
            userRole=user.pms_api_user_role or None,
        )

    @api.private
    def get_user(self, user_id):
        # Share users (portal, public) only read their own user; internal users
        # read any user, as the front lists colleagues. Checked before the
        # lookup, so a missing id gets the same answer.
        if user_id != self.env.uid and not self.env.user._is_internal():
            raise AccessError(_("You can only view your own user."))
        user = self.env["res.users"].sudo().browse(user_id)
        if not user.exists():
            raise MissingError(_("User not found"))
        PmsUserInfo = PmsApiRestUserOutput
        return PmsUserInfo(
            userId=user.id,
            userName=user.name,
            userFirstName=user.firstname if user.firstname else "",
            userEmail=user.email if user.email else "",
            userPhone=user.phone if user.phone else "",
            userImageBase64=user.image_1920 if user.image_1920 else "",
            userImageUrl=url_image_pms_api_rest(
                "res.partner", user.partner_id.id, "image_1024"
            ),
        )

    @api.private
    def write_user(self, user_id, input_data):
        # Only the user itself or an access rights manager edits a user.
        # Checked before the lookup, so a missing id gets the same answer.
        if user_id != self.env.uid and not self.env.user.has_group(
            "base.group_erp_manager"
        ):
            raise AccessError(_("You can only edit your own user."))
        user = self.env["res.users"].sudo().browse(user_id)
        if not user.exists():
            raise MissingError(_("User not found"))
        user.write(
            {
                "name": input_data.userName,
                "email": input_data.userEmail,
                "phone": input_data.userPhone,
            }
        )
        if input_data.userImageBase64 is not None:
            with tempfile.NamedTemporaryFile(delete=False) as f:
                f.write(base64.b64decode(input_data.userImageBase64))
                temp_path = f.name

            with open(temp_path, "rb") as f:
                user_image = f.read()
            os.unlink(temp_path)

            user.write(
                {
                    "image_1024": base64.b64encode(user_image),
                }
            )
        else:
            user.write(
                {
                    "image_1024": "",
                }
            )
        return True

    @api.private
    def change_password(self, user_id, input_data):
        # Only the user itself changes its password: res.users.change_password
        # always applies to the current user anyway.
        if user_id != self.env.uid:
            raise AccessError(_("You can only change your own password."))
        user = self.env["res.users"].sudo().browse(user_id)
        if not user.exists():
            raise MissingError(_("User not found"))
        try:
            user.with_user(user)._check_credentials(
                {
                    "type": "password",
                    "login": user.login,
                    "password": input_data.password,
                },
                {"interactive": True},
            )
        except AccessDenied as e:
            raise werkzeug.exceptions.Unauthorized(_("Wrong password")) from e

        user.change_password(input_data.password, input_data.newPassword)

        PmsUserInfo = PmsApiRestUserLoginOutput
        return PmsUserInfo(
            login=user.login,
        )
