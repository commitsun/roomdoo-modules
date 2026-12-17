import logging
import math
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessDenied

from odoo.addons.pms_api_rest.models.res_users import escape_like

_logger = logging.getLogger(__name__)

# Seconds a refresh token stays usable once it has been exchanged.
REFRESH_TOKEN_REUSE_INTERVAL = 60

# How long a password reset link stays valid. The mail tells the time left.
RESET_PASSWORD_VALIDITY = timedelta(hours=1)
# Reset mails one user can receive within RESET_PASSWORD_WINDOW.
RESET_PASSWORD_MAX_MAILS = 5
RESET_PASSWORD_WINDOW = timedelta(hours=1)


class ResUsers(models.Model):
    _inherit = "res.users"

    fastapi_refresh_token_ids = fields.One2many("fastapi.user.refresh.token", "user_id")

    feature_flag_ids = fields.Many2many(
        "feature.flag",
        "feature_flag_res_users_rel",
        "user_id",
        "flag_id",
        string="Feature Flags",
    )

    # Fixed window of the reset mail limit: when it opened and the mails sent
    # in it. Only ever read and written as superuser.
    reset_password_window_start = fields.Datetime(
        copy=False, groups="base.group_system"
    )
    reset_password_mail_count = fields.Integer(copy=False, groups="base.group_system")

    @api.model
    def _pms_request_password_reset(self, identifier):
        """Mail a password reset link to the users ``identifier`` stands for.

        Nothing tells the caller whether a user was found or a mail went out,
        so that nobody learns from it which accounts exist.
        """
        app_url = self._pms_app_url()
        if not app_url:
            return
        template = self.env.ref("pms_api_rest.pms_reset_password_email").sudo()
        for user in self._pms_reset_password_recipients(identifier):
            # A user that fails must not keep the others from their mail.
            try:
                with self.env.cr.savepoint():
                    user._pms_send_reset_password_mail(template, app_url)
            except Exception:
                _logger.exception("Password reset mail not sent to user id %s", user.id)

    @api.model
    def _pms_reset_password_recipients(self, identifier):
        """Active users who can enter the PMS, by email or by login.

        Letter case and surrounding spaces are ignored. Several users may
        share an email: each of them gets a link of its own, and the mail says
        which login it is for.
        """
        identifier = (identifier or "").strip()
        if not identifier:
            return self.browse()
        pattern = escape_like(identifier)
        users = self.sudo().search(
            ["|", ("login", "=ilike", pattern), ("email", "=ilike", pattern)]
        )
        return users.filtered(lambda user: user._pms_api_check_access())

    @api.model
    def _pms_app_url(self):
        """Origin of the front, where the reset link points; None without one.

        The parameter ships as the literal ``False`` until it is filled in,
        and a link built from it leads nowhere.
        """
        app_url = self.env["ir.config_parameter"].sudo().get_param("roomdoo_app_url")
        app_url = (app_url or "").strip().rstrip("/")
        if app_url.lower().startswith(("http://", "https://")):
            return app_url
        _logger.warning("No password reset mail: roomdoo_app_url is not a URL")
        return None

    def _pms_send_reset_password_mail(self, template, app_url):
        """Send this user its reset link, unless it already got too many."""
        self.ensure_one()
        user = self.sudo()
        now = fields.Datetime.now()
        if not user._pms_count_reset_password_mail(now):
            _logger.info("Password reset mail limit reached for user id %s", user.id)
            return False
        expiration = user._pms_reset_password_token(now)
        minutes = math.ceil((expiration - now).total_seconds() / 60)
        template.with_context(
            app_url=app_url, reset_password_minutes=minutes
        ).send_mail(user.id, force_send=True)
        return True

    def _pms_count_reset_password_mail(self, now):
        """Count one more mail; False once the limit of the window is reached."""
        self.ensure_one()
        start = self.reset_password_window_start
        if not start or start <= now - RESET_PASSWORD_WINDOW:
            self.write(
                {"reset_password_window_start": now, "reset_password_mail_count": 1}
            )
            return True
        if self.reset_password_mail_count >= RESET_PASSWORD_MAX_MAILS:
            return False
        self.reset_password_mail_count += 1
        return True

    def _pms_reset_password_token(self, now):
        """Expiration of the token the reset link carries.

        A link still valid is sent again rather than replaced, so that asking
        twice does not break the mail that is already on its way.
        """
        self.ensure_one()
        partner = self.partner_id.sudo()
        expiration = partner.signup_expiration
        if (
            partner.signup_token
            and expiration
            and now < expiration <= now + RESET_PASSWORD_VALIDITY
        ):
            return expiration
        expiration = now + RESET_PASSWORD_VALIDITY
        partner.signup_prepare(signup_type="reset", expiration=expiration)
        return expiration

    def _add_refresh_token(self, token, expire):
        self.ensure_one()
        expire_datetime = fields.Datetime.now() + timedelta(seconds=expire)
        self.env["fastapi.user.refresh.token"].sudo().create(
            {"user_id": self.id, "token": token, "expire": expire_datetime}
        )

    @api.model
    def invalidate_refresh_token(self, token):
        self.env["fastapi.user.refresh.token"].sudo().search(
            [("token", "=", token)], limit=1
        ).unlink()

    @api.model
    def retire_refresh_token(self, token):
        # Every tab of the client shares the cookie and renews it on its own, so
        # two of them can present the same token at once. Dropping it on first
        # use logs out all but the fastest one: it lives on for a short while
        # instead, never longer than it already had.
        limit = fields.Datetime.now() + timedelta(seconds=REFRESH_TOKEN_REUSE_INTERVAL)
        self.env["fastapi.user.refresh.token"].sudo().search(
            [("token", "=", token), ("expire", ">", limit)], limit=1
        ).write({"expire": limit})

    def invalidate_all_refresh_tokens(self):
        self.ensure_one()
        self.sudo().fastapi_refresh_token_ids.unlink()

    @api.model
    def get_user_by_refresh_token(self, token):
        token_exists = (
            self.env["fastapi.user.refresh.token"]
            .sudo()
            .search(
                [("token", "=", token), ("expire", ">", fields.Datetime.now())], limit=1
            )
        )
        if token_exists:
            return token_exists.user_id
        else:
            raise AccessDenied()


class FastapiUserRefreshToken(models.Model):
    _name = "fastapi.user.refresh.token"
    _description = "Fastapi refresh tokens"

    user_id = fields.Many2one("res.users")
    token = fields.Char()
    expire = fields.Datetime()

    _sql_constraints = [
        (
            "unique_token",
            "unique(token)",
            "The token must be unique!",
        ),
    ]

    @api.autovacuum
    def _remove_expired_tokens(self):
        domain = [
            ("expire", "<", fields.Datetime.now()),
        ]
        records = self.search(domain, limit=models.GC_UNLINK_LIMIT)
        if len(records) >= models.GC_UNLINK_LIMIT:
            self.env.ref("base.autovacuum_job")._trigger()
        return records.unlink()
