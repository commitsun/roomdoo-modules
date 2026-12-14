Odoo offers in Stripe Checkout only the payment method types of its own list.
This module adds the ones set in a system parameter of each database, such as
Multibanco and MB WAY, which Stripe accepts with the API version that
``payment_stripe`` pins.

They are only added to one-off payments in EUR (``online_redirect`` operations
that are not tokenized): these methods cannot be saved for later payments.
