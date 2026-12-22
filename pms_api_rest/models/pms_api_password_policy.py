import unicodedata

from odoo import api, models
from odoo.exceptions import AccessDenied

# Own minimum length, never below what `auth_password_policy` asks for.
PARAM_MIN_LENGTH = "pms_api_rest.password_min_length"
DEFAULT_MIN_LENGTH = 12
ODOO_MIN_LENGTH_PARAM = "auth_password_policy.minlength"

# A shorter name shows up inside ordinary words: `ana` would reject any phrase
# with `ventana`. Same threshold as the app, so that both agree.
MIN_FORBIDDEN_NAME_LENGTH = 4

# The codes the app knows, in the order it lists them.
RULE_MIN_LENGTH = "minLength"
RULE_LETTER_CASE = "letterCase"
RULE_NUMBER_AND_SYMBOL = "numberAndSymbol"
RULE_NO_USERNAME = "noUsername"
RULE_NOT_CURRENT = "notCurrent"
RULES = (
    RULE_MIN_LENGTH,
    RULE_LETTER_CASE,
    RULE_NUMBER_AND_SYMBOL,
    RULE_NO_USERNAME,
    RULE_NOT_CURRENT,
)


def _to_int(value, default):
    # An unset parameter reads as False, and int(False) is 0, not the default.
    if value is None or value is False or value == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _has_category(password, *prefixes):
    return any(unicodedata.category(char).startswith(prefixes) for char in password)


def _has_symbol(password):
    """Anything that is not a letter, a mark, a number or a space."""
    return any(
        not unicodedata.category(char).startswith(("L", "M", "N"))
        and not char.isspace()
        for char in password
    )


class PmsApiPasswordPolicy(models.AbstractModel):
    """The password policy of the accounts that are required a strong one.

    The app checks the same rules as the user types, from what
    ``GET /password-policy`` says; the server checks them again, because the
    app is only a convenience. The rules mirror the app's regular expressions
    character class by character class, so that both always agree.
    """

    _name = "pms.api.password.policy"
    _description = "Password policy of the PMS APIs"

    @api.model
    def _min_length(self):
        get_param = self.env["ir.config_parameter"].sudo().get_param
        own = _to_int(get_param(PARAM_MIN_LENGTH), DEFAULT_MIN_LENGTH)
        odoo = _to_int(get_param(ODOO_MIN_LENGTH_PARAM), 0)
        return max(own, odoo, 1)

    @api.model
    def _describe(self):
        """What the app needs to show and check the policy."""
        return {"minLength": self._min_length(), "rules": list(RULES)}

    @api.model
    def _unmet_rules(self, user, password, include_current=True):
        """The rules ``password`` breaks for ``user``, in the order of RULES.

        ``include_current`` is off when ``password`` is the current one, as at
        login: it then says whether the password in use has to be replaced.
        """
        password = password or ""
        unmet = []
        if len(password) < self._min_length():
            unmet.append(RULE_MIN_LENGTH)
        if not (_has_category(password, "Lu") and _has_category(password, "Ll")):
            unmet.append(RULE_LETTER_CASE)
        if not (_has_category(password, "Nd") and _has_symbol(password)):
            unmet.append(RULE_NUMBER_AND_SYMBOL)
        if not password or self._contains_username(password, user.sudo().login):
            unmet.append(RULE_NO_USERNAME)
        if include_current and (not password or self._is_current(user, password)):
            unmet.append(RULE_NOT_CURRENT)
        return unmet

    @api.model
    def _contains_username(self, password, login):
        login = login or ""
        mailbox = login.split("@", 1)[0]
        lowered = password.lower()
        return any(
            len(name) >= MIN_FORBIDDEN_NAME_LENGTH and name.lower() in lowered
            for name in (login, mailbox)
        )

    @api.model
    def _is_current(self, user, password):
        try:
            # As the user: the stored password checked is the one of `env.user`.
            user.with_user(user)._check_credentials(password, {"interactive": True})
        except AccessDenied:
            return False
        return True
