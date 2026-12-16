# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""What a Channex booking says about the money the OTA collected.

Pure helpers, shared by the booking revision log and the folio binding, so
both read a message the same way.
"""

import psycopg2

from odoo.addons.queue_job.exception import RetryableJobError

#: Who charges the guest, as Channex states it: the property, or the OTA, when
#: the guest already paid it. Channex can also say nothing, which it documents
#: as usually meaning the property.
PAYMENT_COLLECT = [
    ("property", "Property"),
    ("ota", "OTA"),
]

#: What registering a payment must never swallow, so that queue_job retries the
#: whole import: database concurrency errors (serialization failures, locks not
#: available...) and RetryableJobError.
RETRYABLE_ERRORS = (psycopg2.OperationalError, RetryableJobError)


def channex_amount(value):
    """Channex sends amounts as decimal strings; anything else counts as 0."""
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def payment_collect(payload):
    """Who collects, or False when Channex says nothing we know."""
    value = payload.get("payment_collect")
    return value if value in dict(PAYMENT_COLLECT) else False


def ota_payment_values(payload):
    """The folio binding values for what a booking message says about payment.

    When the OTA collects, the amount of the whole booking is what it charged
    the guest. When the property does, the OTA charged nothing, and a booking
    that goes from one to the other is left to the rules of the sync: what was
    registered is never taken back.
    """
    collect = payment_collect(payload)
    return {
        "payment_collect": collect,
        "ota_paid_amount": channex_amount(payload.get("amount"))
        if collect == "ota"
        else 0.0,
        "ota_payment_currency": payload.get("currency") or False,
    }
