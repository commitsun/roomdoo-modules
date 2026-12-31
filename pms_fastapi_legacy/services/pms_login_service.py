import time
from typing import Annotated

import jwt
import werkzeug.exceptions
from fastapi import Depends

from odoo import _, api, models
from odoo.exceptions import AccessDenied

from odoo.addons.pms_fastapi.dependencies import PublicEnv

from ..dependencies import legacy_input
from ..pms_api_rest_utils import url_image_pms_api_rest
from ..router import legacy_route
from ..schemas.pms_user import PmsApiRestUserInput, PmsApiRestUserOutput

SERVICE = "pms.auth.service"


@legacy_route("POST", ["/login/"], response_model=PmsApiRestUserOutput)
async def login(
    env: PublicEnv,
    user: Annotated[PmsApiRestUserInput, Depends(legacy_input(PmsApiRestUserInput))],
):
    return env[SERVICE].login(user)


class PmsLoginService(models.AbstractModel):
    _name = "pms.auth.service"
    _description = "Legacy PMS API service: login"

    @api.private
    def login(self, user):
        user_record = (
            self.env["res.users"].sudo().search([("login", "=", user.username)])
        )
        # formula = ms_now + 24 hours
        timestamp_expire_in_a_sec = int(time.time()) + 24 * 60 * 60

        if not user_record:
            raise werkzeug.exceptions.Unauthorized(_("wrong user/pass"))
        try:
            # This login cannot ask for a second factor, so it does not promise
            # to: an account protected by one is refused here and has to use
            # the login that can. An API key stays valid, which is the
            # credential meant for callers with nobody in front of them.
            user_record.with_user(user_record)._check_credentials(
                {
                    "type": "password",
                    "login": user_record.login,
                    "password": user.password,
                },
                {"interactive": False},
            )
        except AccessDenied as e:
            raise werkzeug.exceptions.Unauthorized(_("wrong user/pass")) from e
        # Same answer as a wrong password, so that nobody learns from it which
        # accounts exist.
        if not user_record._pms_api_check_access():
            raise werkzeug.exceptions.Unauthorized(_("wrong user/pass"))

        validator = (
            self.env["auth.jwt.validator"].sudo()._get_validator_by_name("api_pms")
        )
        assert len(validator) == 1

        token = jwt.encode(
            {
                "aud": "api_pms",
                "iss": "pms",
                "exp": timestamp_expire_in_a_sec,
                "username": user.username,
            },
            key=validator.secret_key,
            algorithm=validator.secret_algorithm,
        )
        avail_rule_names = []
        for avail_field in user_record.availability_rule_field_ids:
            avail_rule_names.append(avail_field.name)

        return PmsApiRestUserOutput(
            token=token,
            expirationDate=timestamp_expire_in_a_sec,
            userId=user_record.id,
            userName=user_record.name,
            userFirstName=user_record.firstname or None,
            userEmail=user_record.email or None,
            userPhone=user_record.phone or None,
            defaultPropertyId=user_record.pms_property_id.id,
            defaultPropertyName=user_record.pms_property_id.name,
            userImageBase64=user_record.partner_id.image_1024
            if user_record.partner_id.image_1024
            else None,
            userImageUrl=url_image_pms_api_rest(
                "res.partner", user_record.partner_id.id, "image_1024"
            ),
            availabilityRuleFields=avail_rule_names,
            userRole=user_record.pms_api_user_role or None,
        )
