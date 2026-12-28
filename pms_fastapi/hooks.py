API_PMS_VALIDATOR = {
    "name": "api_pms",
    "audience": "api_pms",
    "issuer": "pms",
    "signature_type": "secret",
    "secret_algorithm": "HS256",
    "secret_key": "pms_secret_key_example",
    "user_id_strategy": "login",
    "static_user_id": 1,
    "partner_id_strategy": "email",
    "partner_id_required": False,
    "cookie_enabled": True,
    "renew_cookie_on_response": False,
    "cookie_name": "authorization",
    "cookie_max_age": 900,
}


def post_init_hook(env):
    """Give the PMS API its JWT validator.

    pms_api_rest created it until this module took it over, and its name is
    unique: a database that already has one keeps it as it is, secret and
    cookie settings included, and the record becomes this module's own."""
    validators = env["auth.jwt.validator"]
    validator = validators.search([("name", "=", API_PMS_VALIDATOR["name"])])
    if not validator:
        validator = validators.create(API_PMS_VALIDATOR)
    env["ir.model.data"]._update_xmlids(
        [
            {
                "xml_id": "pms_fastapi.api_pms_validator",
                "record": validator,
                "noupdate": True,
            }
        ]
    )
