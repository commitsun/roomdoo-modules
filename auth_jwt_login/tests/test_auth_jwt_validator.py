from odoo.addons.auth_jwt.exceptions import UnauthorizedInvalidToken
from odoo.addons.base.tests.common import BaseCommon


class TestAuthJwtValidatorLogin(BaseCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.validator = cls.env["auth.jwt.validator"].create(
            {
                "name": "login_validator",
                "signature_type": "secret",
                "secret_algorithm": "HS256",
                "secret_key": "auth_jwt_login_test_secret_key_minimum_32_bytes",
                "audience": "me",
                "issuer": "http://the.issuer",
                "user_id_strategy": "login",
            }
        )
        cls.token_holder = cls.env["res.users"].create(
            {"name": "Token Holder", "login": "token.holder@example.org"}
        )

    def test_username_resolves_to_its_user(self):
        uid = self.validator._get_uid({"username": "token.holder@example.org"})
        self.assertEqual(uid, self.token_holder.id)

    def test_unknown_username_is_rejected(self):
        with self.assertRaises(UnauthorizedInvalidToken):
            self.validator._get_uid({"username": "nobody@example.org"})

    def test_archived_user_is_rejected(self):
        self.token_holder.action_archive()
        with self.assertRaises(UnauthorizedInvalidToken):
            self.validator._get_uid({"username": "token.holder@example.org"})

    def test_payload_without_username_is_rejected(self):
        with self.assertRaises(UnauthorizedInvalidToken):
            self.validator._get_uid({"sub": "token.holder@example.org"})

    def test_other_strategies_keep_their_behaviour(self):
        self.validator.write(
            {"user_id_strategy": "static", "static_user_id": self.token_holder.id}
        )
        uid = self.validator._get_uid({"username": "nobody@example.org"})
        self.assertEqual(uid, self.token_holder.id)
