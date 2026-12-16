def migrate(cr, version):
    """Refresh tokens are now kept as their SHA-256 digest: digest the ones
    already handed out, so that open sessions survive the update. A token is a
    JWT (it has dots) and a digest is plain hex, which makes this idempotent."""
    cr.execute(
        """
        UPDATE fastapi_user_refresh_token
           SET token = encode(sha256(convert_to(token, 'UTF8')), 'hex')
         WHERE token LIKE '%.%'
        """
    )
