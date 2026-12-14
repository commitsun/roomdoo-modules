# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo.tests import tagged

from odoo.addons.payment_stripe.tests.common import StripeCommon

from ..models.payment_transaction import PARAM


@tagged("post_install", "-at_install")
class TestStripeSessionValues(StripeCommon):
    def setUp(self):
        super().setUp()
        self.env["ir.config_parameter"].sudo().set_param(PARAM, "multibanco, mb_way")

    def _session_types(self, tx, pmt_types=("card",)):
        pmt_values = {
            f"payment_method_types[{i}]": pmt for i, pmt in enumerate(pmt_types)
        }
        values = tx._get_common_stripe_session_values(pmt_values, {"id": "cus_test"})
        self.assertEqual(values["customer"], "cus_test")
        return [
            values[f"payment_method_types[{i}]"]
            for i in range(len(values))
            if f"payment_method_types[{i}]" in values
        ]

    def test_one_off_eur_payment_gets_the_extra_types(self):
        tx = self._create_transaction("redirect")
        self.assertEqual(self._session_types(tx), ["card", "multibanco", "mb_way"])

    def test_type_already_offered_is_not_repeated(self):
        tx = self._create_transaction("redirect")
        self.assertEqual(
            self._session_types(tx, ("card", "multibanco")),
            ["card", "multibanco", "mb_way"],
        )

    def test_without_parameter_nothing_changes(self):
        self.env["ir.config_parameter"].sudo().set_param(PARAM, "")
        tx = self._create_transaction("redirect")
        self.assertEqual(self._session_types(tx), ["card"])

    def test_tokenized_payment_keeps_its_types(self):
        tx = self._create_transaction("redirect", tokenize=True)
        self.assertEqual(self._session_types(tx), ["card"])

    def test_other_currency_keeps_its_types(self):
        tx = self._create_transaction("redirect", currency_id=self.currency_usd.id)
        self.assertEqual(self._session_types(tx), ["card"])

    def test_validation_keeps_its_types(self):
        tx = self._create_transaction("redirect", operation="validation")
        self.assertEqual(self._session_types(tx), ["card"])
