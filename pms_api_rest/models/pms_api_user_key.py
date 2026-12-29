# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import ipaddress
import logging
import re

from psycopg2 import sql

from odoo import _, fields, models
from odoo.exceptions import ValidationError

from odoo.addons.base.models.res_users import INDEX_SIZE, KEY_CRYPT_CONTEXT

_logger = logging.getLogger(__name__)

USER_KEY_SCOPE = "pms_api_login"
USER_KEY_MIN_LENGTH = 32
USER_KEY_PATTERN = re.compile(r"^[0-9a-f]+$")
# The widest network a key may be tied to: a provider's fixed range, never a
# whole operator or the internet.
MIN_PREFIX = {4: 24, 6: 64}


class PmsApiUserKey(models.Model):
    """Keys that let a third party open an API session on behalf of a user.

    Some platforms log in to the PMS API as each of their agents, so that what
    they create stays in the agent's name. Handing them the agent's password
    ties both together: every password change breaks the platform, and an
    account with a second factor cannot log in there at all.

    These keys are that platform's credential instead. A model of their own,
    as :class:`one.time.res.users.apikeys` is, so that they are never accepted
    anywhere else: only the PMS API login asks for them, and only from the
    networks each key is tied to. The same key can be stored in several
    databases, which is what lets one platform reach every property of an
    agent with a single secret.
    """

    _name = "pms.api.user.key"
    _inherit = "res.users.apikeys"
    _description = "PMS API user keys"

    allowed_networks = fields.Char(
        string="Allowed networks",
        readonly=True,
        help="Addresses or ranges, separated by commas, the key is accepted from.",
    )

    def init(self):
        super().init()
        self.env.cr.execute(
            sql.SQL(
                "ALTER TABLE {} ADD COLUMN IF NOT EXISTS allowed_networks varchar"
            ).format(sql.Identifier(self._table))
        )

    def _parse_networks(self, networks):
        """Return the networks as a list, or raise if any of them is too wide."""
        parsed = []
        for item in (networks or "").replace(" ", ",").split(","):
            if not item:
                continue
            try:
                network = ipaddress.ip_network(item, strict=False)
            except ValueError as e:
                raise ValidationError(
                    _("%(network)s is not a valid address or range.", network=item)
                ) from e
            if network.prefixlen < MIN_PREFIX[network.version]:
                raise ValidationError(
                    _(
                        "%(network)s is too wide: a key can only be tied to fixed "
                        "addresses or small ranges.",
                        network=item,
                    )
                )
            parsed.append(network)
        if not parsed:
            raise ValidationError(
                _("A key needs at least one address it is accepted from.")
            )
        return parsed

    def _add(self, user, name, key, networks):
        """Store a key chosen by the caller for this user, tied to networks.

        The caller chooses the key so that the same one can be stored in every
        database where the user exists. Only its hash is kept.
        """
        if not USER_KEY_PATTERN.match(key or "") or len(key) < USER_KEY_MIN_LENGTH:
            raise ValidationError(
                _(
                    "The key must be at least %(length)s hexadecimal characters.",
                    length=USER_KEY_MIN_LENGTH,
                )
            )
        parsed = self._parse_networks(networks)
        self.env.cr.execute(
            sql.SQL(
                """
                INSERT INTO {} (name, user_id, scope, key, index, allowed_networks)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id
                """
            ).format(sql.Identifier(self._table)),
            [
                name,
                user.id,
                USER_KEY_SCOPE,
                KEY_CRYPT_CONTEXT.hash(key),
                key[:INDEX_SIZE],
                ",".join(str(network) for network in parsed),
            ],
        )
        key_id = self.env.cr.fetchone()[0]
        _logger.info(
            "PMS API user key %s added for %s (#%s), accepted from %s",
            key_id,
            user.login,
            user.id,
            ",".join(str(network) for network in parsed),
        )
        return self.browse(key_id)

    def _check_credentials(self, *, scope, key):
        """Never a credential through the generic checks: see _check_user_key."""
        return None

    def _check_user_key(self, user, key, address):
        """Return True when the key is this user's and comes from its networks.

        A key that matches but arrives from anywhere else is refused and
        logged, so that a platform moving to a new address shows up in the
        logs instead of as a mystery.
        """
        if not key or not user:
            return False
        self.env.cr.execute(
            sql.SQL(
                """
                SELECT k.id, k.key, k.allowed_networks
                FROM {} k INNER JOIN res_users u ON (u.id = k.user_id)
                WHERE u.active AND k.user_id = %s AND k.index = %s
                """
            ).format(sql.Identifier(self._table)),
            [user.id, key[:INDEX_SIZE]],
        )
        for key_id, hashed, networks in self.env.cr.fetchall():
            if not KEY_CRYPT_CONTEXT.verify(key, hashed):
                continue
            if self._address_allowed(address, networks):
                _logger.info(
                    "PMS API login of %s (#%s) with user key %s from %s",
                    user.login,
                    user.id,
                    key_id,
                    address,
                )
                return True
            _logger.warning(
                "PMS API user key %s of %s (#%s) refused from %s: not in %s",
                key_id,
                user.login,
                user.id,
                address,
                networks,
            )
            return False
        return False

    def _address_allowed(self, address, networks):
        try:
            client = ipaddress.ip_address(address or "")
        except ValueError:
            return False
        if client.version == 6 and client.ipv4_mapped:
            client = client.ipv4_mapped
        for item in (networks or "").split(","):
            try:
                if client in ipaddress.ip_network(item, strict=False):
                    return True
            except ValueError:
                continue
        return False
