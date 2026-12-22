# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import datetime
from types import SimpleNamespace

from freezegun import freeze_time

from odoo.tests import TransactionCase, tagged

from odoo.addons.base_rest.controllers.main import _PseudoCollection
from odoo.addons.component.core import WorkContext
from odoo.addons.pms.tests.common import TestPms

from ..models.pms_api_contact_reveal import (
    PARAM_REVEAL_LIMIT_2FA,
    PARAM_REVEAL_LIMIT_NO_2FA,
    PARAM_REVEAL_MODE,
)
from ..models.pms_api_listing_limits import (
    PARAM_MASK_CONTACT_EXEMPT,
    PARAM_MASK_CONTACT_EXEMPT_ADDRESSES,
)

LOGGER = "odoo.addons.pms_api_rest.models.pms_api_contact_reveal"
INTEGRATION = "203.0.113.7"
NOW = "2026-12-22 18:20:00"


@tagged("post_install", "-at_install")
@freeze_time(NOW)
class TestContactReveal(TransactionCase):
    """Each user sees in full a limited number of distinct contacts per hour,
    fewer without two-factor authentication. Past it, the log gets one warning
    line per user and hour and, when enforced, the rest of the hour comes with
    hints only."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = cls.env["res.users"].create(
            {"name": "Reveal user", "login": "reveal_user"}
        )
        cls.partners = cls.env["res.partner"].create(
            [{"name": f"Reveal contact {n}"} for n in range(5)]
        )

    def _set(self, key, value):
        self.env["ir.config_parameter"].sudo().set_param(key, value)

    def _reveal(self, partner, user=None):
        env = self.env(user=user or self.user)
        return env["pms.api.contact.reveal"].reveal(partner)

    def _rows(self, user=None):
        return self.env["pms.api.contact.reveal"].search(
            [("user_id", "=", (user or self.user).id)]
        )

    def _warnings(self, logs):
        return [line for line in logs.output if "contact reveal quota exceeded" in line]

    def _give_two_factor(self, user):
        if "totp_secret" not in user._fields:
            self.skipTest("two-factor authentication is not installed")
        user.sudo().totp_secret = "JBSWY3DPEHPK3PXP"

    def test_log_is_the_default_and_never_masks(self):
        self._set(PARAM_REVEAL_LIMIT_NO_2FA, "2")
        with self.assertLogs(LOGGER, "WARNING") as logs:
            shown = [self._reveal(partner) for partner in self.partners]
        self.assertEqual(shown, [True] * 5)
        self.assertEqual(
            self._warnings(logs),
            [
                f"WARNING:{LOGGER}:contact reveal quota exceeded: "
                f"user={self.user.id} count=3 limit=2 two_factor=False mode=log"
            ],
        )
        self.assertEqual(len(self._rows()), 5)
        self.assertFalse(any(self._rows().mapped("masked")))

    def test_enforce_masks_the_rest_of_the_hour(self):
        self._set(PARAM_REVEAL_MODE, "enforce")
        self._set(PARAM_REVEAL_LIMIT_NO_2FA, "2")
        first, second, third, fourth = self.partners[:4]
        with self.assertLogs(LOGGER, "WARNING") as logs:
            self.assertTrue(self._reveal(first))
            self.assertTrue(self._reveal(second))
            self.assertFalse(self._reveal(third))
            # the contacts already shown this hour still are
            self.assertTrue(self._reveal(first))
            self.assertFalse(self._reveal(fourth))
            self.assertFalse(self._reveal(third))
        self.assertEqual(
            self._warnings(logs),
            [
                f"WARNING:{LOGGER}:contact reveal quota exceeded: "
                f"user={self.user.id} count=3 limit=2 two_factor=False mode=enforce"
            ],
        )
        rows = self._rows()
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows.filtered("masked").mapped("contact"), [fourth, third])

    def test_the_next_hour_starts_again(self):
        self._set(PARAM_REVEAL_MODE, "enforce")
        self._set(PARAM_REVEAL_LIMIT_NO_2FA, "1")
        self.assertTrue(self._reveal(self.partners[0]))
        self.assertFalse(self._reveal(self.partners[1]))
        with freeze_time("2026-12-22 19:05:00"):
            self.assertTrue(self._reveal(self.partners[1]))
            self.assertFalse(self._reveal(self.partners[2]))

    def test_a_contact_counts_once_per_hour(self):
        for _attempt in range(3):
            self.assertTrue(self._reveal(self.partners[0]))
        self.assertEqual(len(self._rows()), 1)

    def test_zero_without_two_factor_hides_every_detail(self):
        """Enforced with a limit of 0 for accounts without two-factor
        authentication: they never get a detail in full, the others do."""
        self._set(PARAM_REVEAL_MODE, "enforce")
        self._set(PARAM_REVEAL_LIMIT_NO_2FA, "0")
        with self.assertLogs(LOGGER, "WARNING") as logs:
            self.assertFalse(self._reveal(self.partners[0]))
            self.assertFalse(self._reveal(self.partners[1]))
        self.assertEqual(len(self._warnings(logs)), 1)
        self.assertIn("count=1 limit=0 two_factor=False", logs.output[0])
        self._give_two_factor(self.user)
        self.assertTrue(self._reveal(self.partners[0]))
        self.assertTrue(self._reveal(self.partners[1]))

    def test_two_factor_has_its_own_limit(self):
        self._set(PARAM_REVEAL_MODE, "enforce")
        self._set(PARAM_REVEAL_LIMIT_2FA, "3")
        self._set(PARAM_REVEAL_LIMIT_NO_2FA, "1")
        self._give_two_factor(self.user)
        with self.assertLogs(LOGGER, "WARNING") as logs:
            shown = [self._reveal(partner) for partner in self.partners]
        self.assertEqual(shown, [True, True, True, False, False])
        self.assertIn("count=4 limit=3 two_factor=True mode=enforce", logs.output[0])

    def test_users_are_counted_apart(self):
        self._set(PARAM_REVEAL_MODE, "enforce")
        self._set(PARAM_REVEAL_LIMIT_NO_2FA, "1")
        other = self.env["res.users"].create(
            {"name": "Other reveal user", "login": "reveal_other"}
        )
        self.assertTrue(self._reveal(self.partners[0]))
        self.assertTrue(self._reveal(self.partners[1], user=other))
        self.assertFalse(self._reveal(self.partners[1]))

    def test_off_counts_nothing(self):
        self._set(PARAM_REVEAL_MODE, "off")
        self._set(PARAM_REVEAL_LIMIT_NO_2FA, "0")
        self.assertTrue(self._reveal(self.partners[0]))
        self.assertFalse(self._rows())

    def test_an_unknown_mode_only_counts(self):
        self._set(PARAM_REVEAL_MODE, "enforced")
        self._set(PARAM_REVEAL_LIMIT_NO_2FA, "0")
        with self.assertLogs(LOGGER, "WARNING"):
            self.assertTrue(self._reveal(self.partners[0]))
        self.assertEqual(len(self._rows()), 1)

    def test_unreadable_limits_take_the_defaults(self):
        reveal = self.env["pms.api.contact.reveal"]
        self._set(PARAM_REVEAL_LIMIT_NO_2FA, "many")
        self.assertEqual(reveal._limit(two_factor=False), 20)
        self.assertEqual(reveal._limit(two_factor=True), 150)
        self._set(PARAM_REVEAL_LIMIT_2FA, "-5")
        self.assertEqual(reveal._limit(two_factor=True), 0)

    def test_exempt_logins_are_not_counted_from_their_addresses(self):
        self._set(PARAM_REVEAL_MODE, "enforce")
        self._set(PARAM_REVEAL_LIMIT_NO_2FA, "0")
        self._set(PARAM_MASK_CONTACT_EXEMPT, self.user.login)
        self._set(PARAM_MASK_CONTACT_EXEMPT_ADDRESSES, INTEGRATION)
        limits = type(self.env["pms.api.listing.limits"])
        self.patch(limits, "_client_address", lambda self: INTEGRATION)
        self.assertTrue(self._reveal(self.partners[0]))
        self.assertFalse(self._rows())
        self.patch(limits, "_client_address", lambda self: "198.51.100.9")
        self.assertFalse(self._reveal(self.partners[0]))

    def test_concurrent_records_never_fail(self):
        reveal = self.env["pms.api.contact.reveal"]
        hour = datetime.datetime(2026, 12, 22, 18)
        reference = f"res.partner,{self.partners[0].id}"
        self.assertTrue(reveal._record(self.user, hour, reference, masked=False))
        self.assertFalse(reveal._record(self.user, hour, reference, masked=False))
        self.assertFalse(reveal._record(self.user, hour, reference, masked=True))
        self.assertEqual(len(self._rows()), 1)

    def test_old_rows_are_cleaned(self):
        reveal = self.env["pms.api.contact.reveal"]
        for hours_ago, partner in ((49, self.partners[0]), (47, self.partners[1])):
            hour = datetime.datetime(2026, 12, 22, 18) - datetime.timedelta(
                hours=hours_ago
            )
            reveal._record(self.user, hour, f"res.partner,{partner.id}", False)
        reveal._gc_contact_reveals()
        self.assertEqual(self._rows().mapped("contact"), [self.partners[1]])

    def test_without_its_table_nothing_is_counted_nor_fails(self):
        """A server restarted with this code before the module is updated
        serves the details in full instead of failing them."""
        self._set(PARAM_REVEAL_MODE, "enforce")
        self._set(PARAM_REVEAL_LIMIT_NO_2FA, "0")
        self.env.cr.execute(
            "ALTER TABLE pms_api_contact_reveal RENAME TO pms_api_contact_reveal_old"
        )
        # Rolled back with the test; the next one has to look for it again
        self.registry._pms_api_contact_reveal_table = False
        self.addCleanup(setattr, self.registry, "_pms_api_contact_reveal_table", False)
        self.assertTrue(self._reveal(self.partners[0]))
        self.env["pms.api.contact.reveal"]._gc_contact_reveals()
        self.assertFalse(self.registry._pms_api_contact_reveal_table)

    def test_the_hints_of_a_response(self):
        response = SimpleNamespace(
            email="holder@example.org",
            partnerPhone="+34 600 123 789",
            fiscalIdNumber="ES12345678Z",
            documentNumber="",
            phones=[SimpleNamespace(type="mobile", number="600 555 321")],
            idNumbers=[SimpleNamespace(id=1, name="X1234567L")],
            identificationDocument=SimpleNamespace(type="DNI", number="Y7654987G"),
            name="Holder",
        )
        self.env["pms.api.contact.reveal"].mask_response(response)
        self.assertEqual(response.email, "ho***@example.org")
        self.assertEqual(response.partnerPhone, "***789")
        self.assertEqual(response.fiscalIdNumber, "***678")
        self.assertEqual(response.documentNumber, "")
        self.assertEqual(response.phones[0].number, "***321")
        self.assertEqual(response.idNumbers[0].name, "***567")
        self.assertEqual(response.identificationDocument.number, "***987")
        self.assertEqual(response.name, "Holder")


@tagged("post_install", "-at_install")
class TestContactRevealLegacyApi(TestPms):
    """The legacy API endpoints that give the details of a folio, its guests or
    a contact count them, and come with hints past an enforced limit."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(user=cls.env["res.users"].browse(1))
        cls.env.user.pms_property_ids = [(4, cls.pms_property1.id)]
        room_type = cls.env["pms.room.type"].create(
            {
                "pms_property_ids": [cls.pms_property1.id],
                "name": "Reveal",
                "default_code": "RVL",
                "class_id": cls.room_type_class1.id,
                "list_price": 50,
            }
        )
        room = cls.env["pms.room"].create(
            {
                "pms_property_id": cls.pms_property1.id,
                "name": "Room R1",
                "room_type_id": room_type.id,
                "capacity": 2,
            }
        )
        channel = cls.env["pms.sale.channel"].create(
            {"name": "Reveal door", "channel_type": "direct"}
        )
        checkin = datetime.date.today() + datetime.timedelta(days=10)
        cls.reservation = cls.env["pms.reservation"].create(
            {
                "pms_property_id": cls.pms_property1.id,
                "checkin": checkin,
                "checkout": checkin + datetime.timedelta(days=2),
                "adults": 1,
                "room_type_id": room_type.id,
                "preferred_room_id": room.id,
                "partner_name": "Reveal booker",
                "sale_channel_origin_id": channel.id,
            }
        )
        cls.folio = cls.reservation.folio_id
        cls.folio.write({"email": "booker@example.org", "mobile": "+34 600 123 789"})
        cls.guest = cls.reservation.checkin_partner_ids[:1]
        cls.guest.write({"email": "guest@example.org", "mobile": "+34 600 555 321"})
        cls.partner = cls.env["res.partner"].create(
            {
                "name": "Reveal partner",
                "email": "partner@example.org",
                "phone": "+34 981 000 123",
            }
        )

    def _service(self, usage):
        collection = _PseudoCollection("pms.services", self.env)
        work = WorkContext(
            model_name="rest.service.registration", collection=collection
        )
        return work.component(usage=usage)

    def _enforce(self, limit):
        set_param = self.env["ir.config_parameter"].sudo().set_param
        set_param(PARAM_REVEAL_MODE, "enforce")
        set_param(PARAM_REVEAL_LIMIT_NO_2FA, str(limit))

    def test_the_folio_detail_is_masked_past_the_limit(self):
        self._enforce(0)
        folio = self._service("folios").get_folio(self.folio.id)
        self.assertEqual(folio.partnerEmail, "bo***@example.org")
        self.assertEqual(folio.partnerPhone, "***789")
        self.assertEqual(self.folio.email, "booker@example.org")

    def test_the_folio_detail_counts_in_log_mode(self):
        folio = self._service("folios").get_folio(self.folio.id)
        self.assertEqual(folio.partnerEmail, "booker@example.org")
        rows = self.env["pms.api.contact.reveal"].search(
            [("user_id", "=", self.env.uid)]
        )
        self.assertEqual(len(rows), 1)

    def test_the_guests_are_masked_past_the_limit(self):
        self._enforce(0)
        for guests in (
            self._service("folios").get_folio_checkin_partners(self.folio.id),
            self._service("reservations").get_checkin_partners(self.reservation.id),
        ):
            guest = {info.id: info for info in guests}[self.guest.id]
            self.assertEqual(guest.email, "gu***@example.org")
            self.assertEqual(guest.mobile, "***321")

    def test_the_contact_detail_is_masked_past_the_limit(self):
        self._enforce(1)
        service = self._service("partners")
        self.assertEqual(
            service.get_partner(self.partner.id).email, "partner@example.org"
        )
        other = self.partner.copy({"email": "other@example.org"})
        detail = service.get_partner(other.id)
        self.assertEqual(detail.email, "ot***@example.org")
        self.assertEqual(detail.phone, "***123")
