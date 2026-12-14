# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo import models

PARAM = "payment_stripe.extra_payment_method_types"  # e.g. "multibanco,mb_way"


class PaymentTransaction(models.Model):
    _inherit = "payment.transaction"

    def _get_common_stripe_session_values(self, pmt_values, customer):
        """Append the payment method types listed in the system parameter.

        Stripe accepts them with the API version pinned by payment_stripe
        (2019-05-16); only Odoo's hard-coded list keeps them out of Checkout.
        Only for one-off EUR payments: these methods cannot be tokenized.
        """
        extra = self.env["ir.config_parameter"].sudo().get_param(PARAM, "")
        extra = [t.strip() for t in extra.split(",") if t.strip()]
        if (
            extra
            and self.operation == "online_redirect"
            and not self.tokenize
            and self.currency_id.name == "EUR"
        ):
            types = list(pmt_values.values())
            types += [t for t in extra if t not in types]
            pmt_values = {f"payment_method_types[{i}]": t for i, t in enumerate(types)}
        return super()._get_common_stripe_session_values(pmt_values, customer)
