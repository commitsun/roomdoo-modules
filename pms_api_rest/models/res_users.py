import logging
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import str2bool

from odoo.addons.base.models.res_users import INDEX_SIZE, KEY_CRYPT_CONTEXT

_logger = logging.getLogger(__name__)

ONE_TIME_KEY_MAX_AGE = 2 * 60

# While this parameter is off, a refused user is only logged and still let in.
API_ACCESS_ENFORCE_PARAM = "pms_api_rest.api_access_enforce"

# The steps a login may owe before it gets a session, in the order they are
# asked for: a new password first, so that the second factor is set up by
# whoever chose it.
ACCESS_STEP_PASSWORD = "password"
ACCESS_STEP_TWO_FACTOR = "two-factor"
ACCESS_STEP_FIELDS = (
    "pms_api_renew_password",
    "pms_api_strong_password",
    "pms_api_require_two_factor",
)


class ResUsers(models.Model):
    _inherit = "res.users"

    # No default on purpose: a portal user needs a role to use the PMS APIs, so
    # anyone who signs up on their own must not be handed one.
    pms_api_user_role = fields.Selection(
        help="Role of the user in the PMS. A portal user without a role cannot "
        "use the PMS APIs, unless it is a PMS API client.",
        selection=[
            ("receptionist", "Receptionist"),
            ("manager", "Manager"),
            ("revenue", "Revenue"),
            ("administration", "Administration"),
        ],
    )
    availability_rule_field_ids = fields.Many2many(
        string="Availability Rules",
        help="Configurable availability rules",
        comodel_name="ir.model.fields",
        default=lambda self: self._get_default_avail_rule_fields(),
        relation="ir_model_fields_res_users_rel",
        column1="ir_model_fields",
        column2="res_users",
    )
    pms_api_client = fields.Boolean(
        help="PMS API Client",
    )
    url_endpoint_prices = fields.Char(
        help="URL Endpoint Prices",
    )
    url_endpoint_availability = fields.Char(
        help="URL Endpoint Availability",
    )
    url_endpoint_rules = fields.Char(
        help="URL Endpoint Rules",
    )
    external_public_token = fields.Char(
        help="External Public Token",
    )
    # What the next login through the app requires before letting the user in.
    # None of them is set on anybody by default: marking is a decision taken
    # account by account. Never on the account of an API client, which has
    # nobody in front of it to take the steps.
    pms_api_renew_password = fields.Boolean(
        string="Renew password at next login",
        copy=False,
        groups="base.group_system",
        help="The next login through the PMS app asks for a new password before "
        "letting the user in. It is cleared once the password is renewed.",
    )
    pms_api_strong_password = fields.Boolean(
        string="Require a strong password",
        copy=False,
        groups="base.group_system",
        help="A password that does not follow the password policy has to be "
        "replaced at the next login through the PMS app.",
    )
    pms_api_require_two_factor = fields.Boolean(
        string="Require two-factor authentication",
        copy=False,
        groups="base.group_system",
        help="Logins through the PMS app ask to set up two-factor "
        "authentication before letting the user in, for as long as it is off.",
    )

    def _pms_api_access_allowed(self):
        """Whether this user is meant to use the PMS APIs at all.

        Internal users always are. A portal user only when it works at a
        property, which until there are proper roles is told by having a PMS
        role, or when it is the account of an API client (channel managers,
        pre-check-in apps, booking engines...). Any other portal user, such as
        a customer who signed up on a website, has no business there.
        """
        self.ensure_one()
        return not self.share or bool(self.pms_api_user_role) or self.pms_api_client

    def _pms_api_check_access(self):
        """Return False when this user has to be turned away from the PMS APIs.

        The refusal is logged either way. Until the enforce parameter is on it
        is only logged, so that the accounts that still need a role can be
        found before anybody is locked out.
        """
        self.ensure_one()
        user = self.sudo()
        if user._pms_api_access_allowed():
            return True
        enforce = str2bool(
            user.env["ir.config_parameter"].get_param(API_ACCESS_ENFORCE_PARAM, "0"),
            default=False,
        )
        _logger.warning(
            "PMS API access %s for portal user %s (id %s): no PMS role and not "
            "an API client",
            "refused" if enforce else "would be refused",
            user.login,
            user.id,
        )
        return not enforce

    def _pms_api_password_is_weak(self, password):
        """Whether the password just presented has to be replaced.

        Only for the accounts required a strong password, and only at login:
        it is the one moment the server sees the password in clear.
        """
        self.ensure_one()
        if not password or not self.sudo().pms_api_strong_password:
            return False
        return bool(
            self.env["pms.api.password.policy"]._unmet_rules(
                self, password, include_current=False
            )
        )

    def _pms_api_pending_access_steps(self, weak_password=False):
        """The steps this user still owes before getting a session, in order."""
        self.ensure_one()
        user = self.sudo()
        steps = []
        if user.pms_api_renew_password or weak_password:
            steps.append(ACCESS_STEP_PASSWORD)
        if user.pms_api_require_two_factor and not user._mfa_type():
            steps.append(ACCESS_STEP_TWO_FACTOR)
        return steps

    def _pms_api_steps_cannot_be_taken(self):
        """Whether nobody will ever take the required steps on this account.

        An API client has nobody in front of it. A person let in from host
        (``roomdoo_host_sso``) never logs in here with a password while the
        access lasts. A portal user that host took over and then gave back
        logs in with its own password again, although it is still told as
        created by host: what that module says about the access in course
        wins over the raw field.
        """
        self.ensure_one()
        user = self.sudo()
        if user.pms_api_client:
            return True
        if hasattr(user, "_host_sso_in_access"):
            return bool(user._host_sso_in_access())
        return bool("host_sso_user" in user._fields and user.host_sso_user)

    def _pms_api_steps_can_be_required(self):
        """The users of this set that may be required steps at their next login.

        None who can never take them, nor whoever is marking, who would lose
        the session in use.
        """
        return self.filtered(
            lambda user: user.id != self.env.uid
            and not user._pms_api_steps_cannot_be_taken()
        )

    @api.constrains(*ACCESS_STEP_FIELDS, "pms_api_client")
    def _check_pms_api_access_steps(self):
        # The bulk actions leave these accounts out, but the form does not:
        # a marked account that can never take the steps is only locked out,
        # with errors that do not say why.
        for user in self.sudo():
            if (
                any(user[field] for field in ACCESS_STEP_FIELDS)
                and user._pms_api_steps_cannot_be_taken()
            ):
                raise ValidationError(
                    _(
                        "%(user)s cannot be required steps at the next login: "
                        "nobody can take them on an API client or on a user "
                        "let in from host.",
                        user=user.display_name,
                    )
                )

    @api.model
    def _get_invalidation_fields(self):
        # check() keeps every user id and password it let in, per worker, until
        # the caches are cleared: without this, a password that XML-RPC or
        # JSON-RPC took before the marking would still be taken after it.
        return super()._get_invalidation_fields() | set(ACCESS_STEP_FIELDS)

    def _rpc_api_keys_only(self):
        # A password alone must not open what the required steps guard: while
        # they are pending, the logins that cannot ask for them take API keys
        # only, as they do for an account with a second factor.
        self.ensure_one()
        return (
            bool(self._pms_api_pending_access_steps()) or super()._rpc_api_keys_only()
        )

    def _get_default_avail_rule_fields(self):
        """Fields the calendar lets a user edit, by default.

        What reaches the API is the list of field NAMES, and it has to stay
        the same. The commercial inventory moved to ``pms.inventory.rule``,
        but its fields are still called ``quota`` and ``max_avail``, so
        pointing at the new model keeps the payload byte for byte identical
        while the record behind it is the right one.
        """
        return (
            self.env["ir.model.fields"]
            .search(
                [
                    "|",
                    "&",
                    ("model_id", "=", "pms.availability.plan.rule"),
                    ("name", "=", "min_stay"),
                    "&",
                    ("model_id", "=", "pms.inventory.rule"),
                    ("name", "=", "quota"),
                ]
            )
            .ids
        )


class OneTimeAPIKeys(models.Model):
    """Keys that open a session for their owner without a password.

    A model of their own, as :class:`auth_totp.device` is, so that a key meant
    to walk past the second factor on one route is never a credential anywhere
    else. Only the controller that hands these links out accepts them, and it
    asks for them by scope and by owner.

    They are spent on arrival, but until then each one stands in for both
    factors, so the shorter they are alive the less there is to lose. The link
    they travel in is asked for at the moment it is followed, so seconds are
    enough and this is already generous.
    """

    _name = "one.time.res.users.apikeys"
    _inherit = "res.users.apikeys"

    def _check_credentials(self, *, scope, key):
        assert scope, "scope is required"
        index = key[:INDEX_SIZE]
        self.env.cr.execute(
            f"""
            SELECT k.id as id, user_id, key
            FROM {self._table} k INNER JOIN res_users u ON (u.id = user_id)
            WHERE u.active and index = %s AND (scope IS NULL OR scope = %s)
            AND k.create_date > (NOW() AT TIME ZONE 'UTC'
                                 - INTERVAL '%s SECONDS')
        """,
            [index, scope, ONE_TIME_KEY_MAX_AGE],
        )
        for id, user_id, current_key in self.env.cr.fetchall():
            if KEY_CRYPT_CONTEXT.verify(key, current_key):
                self.sudo().browse(id).unlink()
                return user_id

    def _check_credentials_for_uid(self, *, scope, key, uid):
        """Return True when the key is this user's, as `auth_totp.device` does."""
        assert uid, "uid is required"
        return self._check_credentials(scope=scope, key=key) == uid

    @api.autovacuum
    def _gc_spent_keys(self):
        """What the check above already refuses, dropped so it stops piling up."""
        expiry = fields.Datetime.now() - timedelta(seconds=ONE_TIME_KEY_MAX_AGE)
        self.sudo().search([("create_date", "<", expiry)]).unlink()
