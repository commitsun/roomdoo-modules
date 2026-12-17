# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import datetime

from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged

from ..models.pms_api_listing_limits import (
    PARAM_LIMITS_EXEMPT_ADDRESSES,
    PARAM_MASK_CONTACT_EXEMPT,
    PARAM_MASK_CONTACT_EXEMPT_ADDRESSES,
)

INTEGRATION = "203.0.113.7"
ELSEWHERE = "198.51.100.9"


@tagged("post_install", "-at_install")
class TestListingExemptAddresses(TransactionCase):
    """An integration is let out of the listing bounds, or given the contact
    details in full, by the address it calls from: never by its login alone."""

    @classmethod
    def setUpClass(cls):
        cls_result = super().setUpClass()
        cls.limits = cls.env["pms.api.listing.limits"]
        cls.long_range = (datetime.date(2026, 1, 1), datetime.date(2026, 12, 31))
        return cls_result

    def _set(self, key, value):
        self.env["ir.config_parameter"].sudo().set_param(key, value)

    def _call_from(self, address):
        self.patch(type(self.limits), "_client_address", lambda self: address)

    def test_the_bounds_hold_outside_a_request(self):
        self._set(PARAM_LIMITS_EXEMPT_ADDRESSES, INTEGRATION)
        with self.assertRaises(ValidationError):
            self.limits.check_date_range(*self.long_range)
        with self.assertRaises(ValidationError):
            self.limits.check_unpaged_count(5000, None)

    def test_a_listed_address_is_out_of_the_date_range_and_unpaged_bounds(self):
        self._set(PARAM_LIMITS_EXEMPT_ADDRESSES, f"192.0.2.1, {INTEGRATION}")
        self._call_from(INTEGRATION)
        self.limits.check_date_range(*self.long_range)
        self.limits.check_unpaged_count(5000, None)

    def test_any_other_address_stays_within_the_bounds(self):
        self._set(PARAM_LIMITS_EXEMPT_ADDRESSES, INTEGRATION)
        self._call_from(ELSEWHERE)
        with self.assertRaises(ValidationError):
            self.limits.check_date_range(*self.long_range)
        with self.assertRaises(ValidationError):
            self.limits.check_unpaged_count(5000, None)

    def test_the_page_size_holds_for_a_listed_address(self):
        self._set(PARAM_LIMITS_EXEMPT_ADDRESSES, INTEGRATION)
        self._call_from(INTEGRATION)
        with self.assertRaises(ValidationError):
            self.limits.check_page_size(5000)

    def test_a_network_lists_its_addresses_and_odd_entries_are_skipped(self):
        self._set(PARAM_LIMITS_EXEMPT_ADDRESSES, "not an address, , 203.0.113.0/24")
        self._call_from(INTEGRATION)
        self.limits.check_unpaged_count(5000, None)
        self._call_from("not an address either")
        with self.assertRaises(ValidationError):
            self.limits.check_unpaged_count(5000, None)

    def test_an_exempt_login_needs_its_address_to_get_the_contact(self):
        self._set(PARAM_MASK_CONTACT_EXEMPT, self.env.user.login)
        # no addresses listed: the login alone exempts nobody
        self._call_from(INTEGRATION)
        self.assertTrue(self.limits.contact_is_masked())
        self._set(PARAM_MASK_CONTACT_EXEMPT_ADDRESSES, INTEGRATION)
        self.assertFalse(self.limits.contact_is_masked())
        self._call_from(ELSEWHERE)
        self.assertTrue(self.limits.contact_is_masked())

    def test_a_listed_address_is_not_enough_without_the_login(self):
        self._set(PARAM_MASK_CONTACT_EXEMPT, "someone else")
        self._set(PARAM_MASK_CONTACT_EXEMPT_ADDRESSES, INTEGRATION)
        self._call_from(INTEGRATION)
        self.assertTrue(self.limits.contact_is_masked())

    def test_the_addresses_of_the_bounds_do_not_unmask_the_contact(self):
        self._set(PARAM_MASK_CONTACT_EXEMPT, self.env.user.login)
        self._set(PARAM_LIMITS_EXEMPT_ADDRESSES, INTEGRATION)
        self._call_from(INTEGRATION)
        self.assertTrue(self.limits.contact_is_masked())
