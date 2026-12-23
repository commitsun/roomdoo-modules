import hashlib

from odoo import api, fields, models
from odoo.tools.sql import table_exists


def access_challenge_digest(token):
    """Kept as its SHA-256 digest: whoever reads the table cannot use it."""
    return hashlib.sha256((token or "").encode()).hexdigest()


class PmsFastapiAccessChallenge(models.Model):
    """A login that proved who it is and still owes the steps its account requires.

    Like the challenge of the second factor, on its own it grants nothing: it
    only says which user may hand in a new password or set up a second
    factor, and the session is opened only once nothing is pending. Wrong
    codes are counted here, so that guessing costs the caller its challenge.
    """

    _name = "pms.fastapi.access.challenge"
    _description = "Pending required access steps"

    user_id = fields.Many2one(
        "res.users", required=True, index=True, ondelete="cascade"
    )
    token = fields.Char(required=True, index=True)
    expire = fields.Datetime(required=True)
    attempts = fields.Integer(default=0)
    # The password presented at login broke the policy the account requires.
    weak_password = fields.Boolean()

    _sql_constraints = [
        ("unique_token", "unique(token)", "The token must be unique!"),
    ]

    @api.model
    def _open(self, token):
        # The table is new: a cookie may arrive before the module update
        # creates it, and it is then a login to start over, not an error.
        if not token or not table_exists(self.env.cr, self._table):
            return self.browse()
        return self.search(
            [
                ("token", "=", access_challenge_digest(token)),
                ("expire", ">", fields.Datetime.now()),
            ],
            limit=1,
        )

    @api.autovacuum
    def _remove_expired_challenges(self):
        # The table is new: code may run before the module update creates it.
        if not table_exists(self.env.cr, self._table):
            return self.browse()
        records = self.search([("expire", "<", fields.Datetime.now())])
        return records.unlink()
