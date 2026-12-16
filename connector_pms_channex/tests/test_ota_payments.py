# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from unittest import mock

from freezegun import freeze_time

from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from .test_bookings import ChannexBookingCase


@freeze_time("2026-11-09 12:00:00")
@tagged("post_install", "-at_install")
class TestChannexOtaPayments(ChannexBookingCase):
    """What the OTA already charged the guest, registered on the folio.

    Opt-in per channel. The rules are those of the payments the Wubook
    connector registers from what a channel reports: the amount only goes up,
    nothing registered is ever cancelled nor refunded, and whatever cannot be
    done safely is left to the staff with a note on the folio.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # The notes are written in the language of the property, and these
        # tests read them, whatever languages the database has loaded.
        cls.env["res.lang"]._activate_lang("en_US")
        cls.pms_property.lang = "en_US"
        # The company of these tests has no chart of accounts, and a posted
        # payment needs the little of one that it touches.
        accounts = cls.env["account.account"]

        def account(code, name, account_type, reconcile=False):
            return accounts.create(
                {
                    "code": code,
                    "name": name,
                    "account_type": account_type,
                    "reconcile": reconcile,
                    "company_id": cls.company.id,
                }
            )

        bank = account("CHXP572", "OTA bank", "asset_cash")
        suspense = account("CHXP555", "OTA suspense", "asset_current", True)
        outstanding = account("CHXP431", "OTA outstanding", "asset_current", True)
        account("CHXP430", "OTA receivable", "asset_receivable", True)
        cls.company.write(
            {
                "account_journal_payment_debit_account_id": outstanding.id,
                "account_journal_payment_credit_account_id": outstanding.id,
                "account_journal_suspense_account_id": suspense.id,
            }
        )
        cls.ota_journal = cls.env["account.journal"].create(
            {
                "name": "OTA prepaid",
                "code": "CHXOTA",
                "type": "bank",
                "company_id": cls.company.id,
                "default_account_id": bank.id,
                "suspense_account_id": suspense.id,
            }
        )
        cls.payment_method_line = cls.ota_journal.inbound_payment_method_line_ids[:1]

    def setUp(self):
        super().setUp()
        self.agency, _sale_channel = self._agency()
        self.channel = self._seed_channel(agency=self.agency)
        self.channel.write(
            {
                "register_ota_payments": True,
                "payment_method_line_id": self.payment_method_line.id,
            }
        )

    def _currency(self):
        """The currency of the folios: the one of the pricelist, which is the
        one of the company, which depends on the chart of the database."""
        return self.pricelist.currency_id.name

    def _seed_prepaid(self, external_id="r1", **values):
        """A booking the OTA charged the guest for, which is what Booking.com
        prepaid and Airbnb are."""
        return self._seed_booking(
            external_id=external_id,
            **{"payment_collect": "ota", "currency": self._currency(), **values},
        )

    def _seed_change(self, **values):
        """The same booking, changed: a second message, later."""
        return self._seed_prepaid(
            external_id="r2",
            status="modified",
            inserted_at="2026-11-12T18:20:00.000000",
            **values,
        )

    def _priced_room(self, first, second):
        return self._room(
            amount=f"{first + second:.2f}",
            days={"2026-11-13": f"{first:.2f}", "2026-11-14": f"{second:.2f}"},
        )

    def _binding(self):
        return self._folios()

    def _payments(self, folio):
        return folio.payment_ids.filtered(lambda pay: pay.state == "posted")

    def _notes(self, folio):
        return folio.message_ids.filtered(
            lambda msg: msg.subtype_id == self.env.ref("mail.mt_note")
        ).mapped("body")

    def _assert_note(self, folio, text):
        notes = self._notes(folio)
        self.assertTrue(
            any(text in note for note in notes), f"no note with {text!r}: {notes}"
        )

    # -- registering --------------------------------------------------------

    def test_what_the_ota_charged_is_registered_as_paid(self):
        """The point of it all: a prepaid booking leaves nothing pending, so
        nobody asks the guest to pay it again."""
        self._seed_prepaid()
        self._import()
        binding = self._binding()
        folio = binding.odoo_id
        payment = self._payments(folio)
        self.assertEqual(len(payment), 1)
        self.assertEqual(payment.amount, 153.0)
        self.assertEqual(payment.journal_id, self.ota_journal)
        self.assertEqual(payment.payment_method_line_id, self.payment_method_line)
        self.assertIn("3333333333", payment.ref)
        self.assertEqual(folio.pending_amount, 0.0)
        self.assertEqual(binding.payment_collect, "ota")
        self.assertEqual(binding.ota_paid_amount, 153.0)
        self.assertEqual(binding.ota_paid_registered, 153.0)
        self.assertEqual(binding.ota_payment_ids, payment)
        self.assertEqual(binding.channex_channel_id, self.channel)
        self._assert_note(folio, "registered automatically")

    def test_nothing_is_registered_unless_the_channel_says_so(self):
        """Opt-in: the payments of a channel are the hotel's to register until
        it says otherwise. What the booking says is kept all the same."""
        self.channel.register_ota_payments = False
        self._seed_prepaid()
        self._import()
        binding = self._binding()
        self.assertFalse(self._payments(binding.odoo_id))
        self.assertEqual(binding.payment_collect, "ota")
        self.assertEqual(binding.ota_paid_amount, 153.0)

    def test_nothing_is_registered_when_the_property_collects(self):
        self._seed_prepaid(payment_collect="property")
        self._import()
        binding = self._binding()
        self.assertFalse(self._payments(binding.odoo_id))
        self.assertEqual(binding.ota_paid_amount, 0.0)

    def test_nothing_is_registered_when_channex_does_not_say(self):
        """Channex documents an empty value as usually meaning the property."""
        self._seed_booking()
        self._import()
        binding = self._binding()
        self.assertFalse(binding.payment_collect)
        self.assertFalse(self._payments(binding.odoo_id))

    def test_the_booking_of_an_unknown_channel_is_not_paid(self):
        """No channel, no journal to register it in."""
        self._seed_prepaid(channel_id="never-seen")
        self._import()
        self.assertFalse(self._payments(self._binding().odoo_id))

    def test_it_is_never_registered_twice(self):
        self._seed_prepaid()
        self._import()
        binding = self._binding()
        binding._channex_sync_ota_payments()
        self.assertEqual(len(self._payments(binding.odoo_id)), 1)
        self.assertEqual(binding.ota_paid_registered, 153.0)

    def test_more_than_the_folio_total_is_registered_whole(self):
        """The money was charged; what is missing is probably an extra the
        folio does not have yet."""
        self._seed_prepaid(amount="200.00")
        self._import()
        folio = self._binding().odoo_id
        self.assertEqual(self._payments(folio).amount, 200.0)
        self._assert_note(folio, "exceeds the folio total")

    # -- the booking changes ------------------------------------------------

    def test_a_dearer_booking_registers_the_difference(self):
        self._seed_prepaid()
        self._import()
        self._seed_change(amount="200.00", rooms=[self._priced_room(100.0, 100.0)])
        self._import()
        binding = self._binding()
        payments = self._payments(binding.odoo_id)
        self.assertEqual(sorted(payments.mapped("amount")), [47.0, 153.0])
        self.assertEqual(binding.ota_paid_registered, 200.0)
        self.assertEqual(binding.odoo_id.pending_amount, 0.0)

    def test_a_cheaper_booking_is_left_to_the_staff(self):
        """Payments only go up: refunds are not registered automatically."""
        self._seed_prepaid()
        self._import()
        self._seed_change(amount="100.00", rooms=[self._priced_room(50.0, 50.0)])
        self._import()
        binding = self._binding()
        payments = self._payments(binding.odoo_id)
        self.assertEqual(payments.mapped("amount"), [153.0])
        self.assertEqual(binding.ota_paid_registered, 153.0)
        self._assert_note(binding.odoo_id, "less than the")

    def test_a_cancellation_keeps_what_was_registered(self):
        """The penalty and the refund are the staff's to settle."""
        self._seed_prepaid()
        self._import()
        self._seed_prepaid(
            external_id="r2",
            status="cancelled",
            inserted_at="2026-11-12T18:20:00.000000",
            # Channex zeroes the amounts of the cancellations of some OTAs.
            amount="0.00",
        )
        self._import()
        binding = self._binding()
        folio = binding.odoo_id
        self.assertEqual(folio.state, "cancel")
        self.assertEqual(self._payments(folio).mapped("amount"), [153.0])
        self.assertEqual(binding.ota_paid_amount, 153.0)
        self._assert_note(folio, "Booking cancelled")

    # -- what holds it back -------------------------------------------------

    def test_a_folio_paid_by_hand_is_not_paid_again(self):
        """Until the first automatic payment, the staff's own come first."""
        self.channel.register_ota_payments = False
        self._seed_prepaid()
        self._import()
        folio = self._binding().odoo_id
        folio.do_payment(self.payment_method_line, self.env.user, 153.0, folio)
        self.channel.register_ota_payments = True
        self._seed_change(rooms=[self._room()])
        self._import()
        self.assertEqual(self._payments(folio).mapped("amount"), [153.0])
        self.assertEqual(self._binding().ota_paid_registered, 0.0)
        self._assert_note(folio, "payments registered by hand")

    def test_another_currency_is_not_registered(self):
        other = "JPY" if self._currency() != "JPY" else "GBP"
        self._seed_prepaid(currency=other)
        self._import()
        folio = self._binding().odoo_id
        self.assertFalse(self._payments(folio))
        self._assert_note(folio, other)

    def test_a_payment_that_fails_does_not_lose_the_booking(self):
        folio_class = type(self.env["pms.folio"])
        importer_logger = "odoo.addons.connector_pms_channex.models.pms_folio.importer"
        with mock.patch.object(
            folio_class, "do_payment", side_effect=UserError("No outstanding account")
        ), self.assertLogs(importer_logger, level="ERROR"):
            self._seed_prepaid()
            self.assertEqual(self._import(), {"total": 1, "queued": 1})
        self.assertEqual(self._revision().state, "applied")
        folio = self._binding().odoo_id
        self.assertFalse(self._payments(folio))
        self.assertEqual(self._binding().ota_paid_registered, 0.0)
        self._assert_note(folio, "No outstanding account")

    # -- the booking log ------------------------------------------------------

    def test_the_message_log_says_who_collects(self):
        self._seed_prepaid(payment_type="credit_card", ota_commission="22.95")
        self._import()
        revision = self._revision()
        self.assertEqual(revision.payment_collect, "ota")
        self.assertEqual(revision.payment_type, "credit_card")
        self.assertEqual(revision.ota_commission, 22.95)

    # -- reading it again -----------------------------------------------------

    def _seed_channex_booking(self, **values):
        self.server.seed(
            "bookings",
            [
                {
                    "id": "b1",
                    "property_id": self.property_uuid,
                    "channel_id": "chn-1",
                    "status": "new",
                    "amount": "153.00",
                    "currency": self._currency(),
                    "payment_collect": "ota",
                    "rooms": [self._room()],
                    **values,
                }
            ],
        )

    def test_a_booking_taken_in_before_is_paid_from_the_button(self):
        """For what came in before the channel was set up."""
        self.channel.register_ota_payments = False
        self._seed_booking()
        self._import()
        self.channel.register_ota_payments = True
        self._seed_channex_booking()
        binding = self._binding()
        binding.action_channex_read_ota_payment()
        self.assertEqual(self.server.calls_to("GET", "bookings")[0][1], "bookings/b1")
        self.assertEqual(self._payments(binding.odoo_id).amount, 153.0)
        self.assertEqual(binding.payment_collect, "ota")

    def test_the_button_says_when_the_channel_does_not_register(self):
        self.channel.register_ota_payments = False
        self._seed_booking()
        self._import()
        self._seed_channex_booking()
        with self.assertRaises(UserError):
            self._binding().action_channex_read_ota_payment()

    def test_the_button_says_when_channex_no_longer_has_it(self):
        self._seed_booking()
        self._import()
        with self.assertRaises(UserError):
            self._binding().action_channex_read_ota_payment()

    # -- setting it up --------------------------------------------------------

    def test_registering_needs_an_incoming_payment_method(self):
        with self.assertRaises(ValidationError):
            self.channel.payment_method_line_id = False

    def test_the_payment_method_belongs_to_the_company_of_the_property(self):
        other = self.env["res.company"].create({"name": "Another company"})
        bank, suspense = self.env["account.account"].create(
            [
                {
                    "code": "CHXEW572",
                    "name": "Elsewhere bank",
                    "account_type": "asset_cash",
                    "company_id": other.id,
                },
                {
                    "code": "CHXEW555",
                    "name": "Elsewhere suspense",
                    "account_type": "asset_current",
                    "reconcile": True,
                    "company_id": other.id,
                },
            ]
        )
        journal = self.env["account.journal"].create(
            {
                "name": "Elsewhere",
                "code": "CHXEW",
                "type": "bank",
                "company_id": other.id,
                "default_account_id": bank.id,
                "suspense_account_id": suspense.id,
            }
        )
        with self.assertRaises(ValidationError):
            self.channel.payment_method_line_id = (
                journal.inbound_payment_method_line_ids[:1]
            )
