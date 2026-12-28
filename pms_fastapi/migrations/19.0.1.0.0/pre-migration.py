# The databases that already had pms_fastapi make the validator of the PMS API
# this module's own too (see post_init_hook), so that it outlives pms_api_rest.
# Pre-migrations run before the module is imported, hence the SQL.
ADOPT_API_PMS_VALIDATOR = """
    INSERT INTO ir_model_data (module, name, model, res_id, noupdate)
    SELECT 'pms_fastapi', 'api_pms_validator', 'auth.jwt.validator', v.id, true
    FROM auth_jwt_validator v
    WHERE v.name = 'api_pms'
    AND NOT EXISTS (
        SELECT 1 FROM ir_model_data
        WHERE module = 'pms_fastapi' AND name = 'api_pms_validator'
    )
"""


def migrate(cr, version):
    cr.execute(ADOPT_API_PMS_VALIDATOR)
