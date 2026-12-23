# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import datetime
import re
import threading
from contextlib import contextmanager
from functools import partial
from types import SimpleNamespace
from unittest.mock import patch

import psycopg2
from freezegun import freeze_time
from psycopg2.pool import PoolError

from odoo import api
from odoo.modules import module as odoo_module
from odoo.sql_db import db_connect
from odoo.tests import TransactionCase, tagged

from odoo.addons.base_rest.controllers.main import _PseudoCollection
from odoo.addons.component.core import WorkContext
from odoo.addons.pms.tests.common import TestPms

from ..models import pms_api_contact_reveal as reveal_module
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
HOUR = datetime.datetime(2026, 12, 22, 18)
# What the request cursor must never send for the counts
WRITES = re.compile(r"\s*(INSERT|UPDATE|DELETE|SET|ALTER)\b", re.IGNORECASE)


def enter_test_mode(case):
    """The counts are kept on a cursor of their own, which shares the
    transaction of the test only in the test mode of the registry; outside it
    tests count nothing."""
    if not case.registry.in_test_mode():
        case.registry.enter_test_mode(case.cr)
        case.addCleanup(case.registry.leave_test_mode)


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

    def setUp(self):
        super().setUp()
        enter_test_mode(self)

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
        record = partial(reveal._record, self.env.cr, self.user.id, HOUR)
        reference = f"res.partner,{self.partners[0].id}"
        self.assertTrue(record(reference, masked=False))
        self.assertFalse(record(reference, masked=False))
        self.assertFalse(record(reference, masked=True))
        self.assertEqual(len(self._rows()), 1)

    def test_old_rows_are_cleaned(self):
        reveal = self.env["pms.api.contact.reveal"]
        for hours_ago, partner in ((49, self.partners[0]), (47, self.partners[1])):
            hour = HOUR - datetime.timedelta(hours=hours_ago)
            reference = f"res.partner,{partner.id}"
            reveal._record(self.env.cr, self.user.id, hour, reference, False)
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

    def _failing_counts(self, error, statement=None):
        """Make the cursors of the counts raise `error` when they are opened
        or, given a `statement`, when they send it."""
        cursor = self.registry.cursor

        def failing():
            if not statement:
                raise error
            cr = cursor()
            execute = cr.execute

            def fail(query, *args, **kwargs):
                if str(query).lstrip().upper().startswith(statement):
                    raise error
                return execute(query, *args, **kwargs)

            cr.execute = fail
            return cr

        self.patch(self.registry, "cursor", failing)

    def test_a_lock_timeout_shows_in_full_and_counts_nothing(self):
        """A count that waits too long for a lock is given up: the details are
        shown in full, nothing is counted and the request goes on."""
        self._set(PARAM_REVEAL_MODE, "enforce")
        self._set(PARAM_REVEAL_LIMIT_NO_2FA, "0")
        timeout = psycopg2.errors.LockNotAvailable(
            "canceling statement due to lock timeout"
        )
        self._failing_counts(timeout, statement="INSERT")
        partner = self.partners[0]
        with self.assertLogs(LOGGER, "WARNING") as logs:
            self.assertTrue(self._reveal(partner))
        self.assertEqual(
            logs.output,
            [
                f"WARNING:{LOGGER}:contact reveal quota not counted: "
                f"user={self.user.id} contact=res.partner,{partner.id} "
                "error=LockNotAvailable"
            ],
        )
        self.assertFalse(self._rows())

    def test_a_database_error_shows_in_full(self):
        """Neither does a full pool of connections, nor any other error of the
        database, fail the request."""
        self._set(PARAM_REVEAL_MODE, "enforce")
        self._set(PARAM_REVEAL_LIMIT_NO_2FA, "0")
        self._failing_counts(PoolError("The Connection Pool Is Full"))
        with self.assertLogs(LOGGER, "WARNING") as logs:
            self.assertTrue(self._reveal(self.partners[0]))
            self.assertTrue(self._reveal(self.partners[1]))
        self.assertEqual(len(logs.output), 2)
        self.assertIn("error=PoolError", logs.output[0])
        self.assertFalse(self._rows())

    def test_the_request_cursor_writes_nothing(self):
        """The counts go through a cursor of their own: the one of the request
        only reads, so it holds no lock of them until it is over."""
        self._set(PARAM_REVEAL_MODE, "enforce")
        self._set(PARAM_REVEAL_LIMIT_NO_2FA, "1")
        self.env.flush_all()
        statements = []
        with self.registry.cursor() as request_cr:
            execute = request_cr.execute

            def record(query, *args, **kwargs):
                statements.append(str(query))
                return execute(query, *args, **kwargs)

            request_cr.execute = record
            reveal = api.Environment(request_cr, self.user.id, {})[
                "pms.api.contact.reveal"
            ]
            with self.assertLogs(LOGGER, "WARNING"):
                self.assertTrue(reveal.reveal(self.partners[0]))
                self.assertFalse(reveal.reveal(self.partners[1]))
                self.assertTrue(reveal.reveal(self.partners[0]))
        self.assertTrue(statements)
        self.assertEqual(
            [
                query
                for query in statements
                if WRITES.match(query)
                or "pms_api_contact_reveal" in query
                or "lock_timeout" in query
            ],
            [],
        )
        self.assertEqual(self._rows().filtered("masked").contact, self.partners[1])
        self.assertEqual(len(self._rows()), 2)

    def test_the_contacts_of_one_request_count_one_by_one(self):
        """A response with several contacts, as the guests of a reservation,
        counts each one in a transaction of its own that sees the ones
        before."""
        self._set(PARAM_REVEAL_MODE, "enforce")
        self._set(PARAM_REVEAL_LIMIT_NO_2FA, "2")
        cursors = []
        cursor = self.registry.cursor

        def counted():
            cursors.append(cursor())
            return cursors[-1]

        self.patch(self.registry, "cursor", counted)
        reveal = self.env(user=self.user)["pms.api.contact.reveal"]
        with self.assertLogs(LOGGER, "WARNING"):
            responses = [
                reveal.shown(SimpleNamespace(email=f"guest{n}@example.org"), partner)
                for n, partner in enumerate(self.partners[:3])
            ]
        self.assertEqual(
            [response.email for response in responses],
            ["guest0@example.org", "guest1@example.org", "gu***@example.org"],
        )
        self.assertEqual(len(cursors), 3)
        self.assertTrue(all(cr._closed for cr in cursors))

    def test_the_lock_timeout_stays_with_the_count(self):
        """The count waits for a lock at most LOCK_TIMEOUT; the transaction it
        shares under tests keeps its own timeout."""
        reveal = self.env["pms.api.contact.reveal"]
        count = type(reveal)._count
        seen = []

        def spy(model, cr, *args):
            cr.execute("SHOW lock_timeout")
            seen.append(cr.fetchone()[0])
            return count(model, cr, *args)

        self.patch(type(reveal), "_count", spy)
        self.env.cr.execute("SHOW lock_timeout")
        before = self.env.cr.fetchone()[0]
        self.assertTrue(self._reveal(self.partners[0]))
        self.assertEqual(seen, [reveal_module.LOCK_TIMEOUT])
        self.env.cr.execute("SHOW lock_timeout")
        self.assertEqual(self.env.cr.fetchone()[0], before)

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
@freeze_time(NOW)
class TestContactRevealTransactions(TransactionCase):
    """The counts of a request are committed at once on a connection of their
    own, and wait for a lock held elsewhere no longer than LOCK_TIMEOUT. These
    tests leave the transaction of the test, as a server does: they count a
    user and a contact that are committed, and remove what they commit."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = cls.env.ref("base.user_admin")
        cls.contact = cls.env.ref("base.partner_admin")
        cls.reference = f"res.partner,{cls.contact.id}"

    def _connection(self):
        """A connection of its own, that waits for no lock long."""
        cr = db_connect(self.env.cr.dbname).cursor()
        self.addCleanup(cr.close)
        cr.execute("SELECT set_config('lock_timeout', '2s', true)")
        return cr

    def _forget(self):
        cr = self._connection()
        cr.execute(
            "DELETE FROM pms_api_contact_reveal "
            "WHERE user_id = %s AND hour = %s AND contact = %s",
            (self.user.id, HOUR, self.reference),
        )
        cr.commit()

    @contextmanager
    def _as_a_server(self):
        """Count as a server does, on cursors of their own."""
        self.assertFalse(self.registry.in_test_mode())
        with patch.object(odoo_module, "current_test", False):
            yield

    def _reveal(self):
        return self.env(user=self.user)["pms.api.contact.reveal"].reveal(self.contact)

    def _locks(self):
        """The locks of the transaction of the test on the counts."""
        self.env.cr.execute(
            "SELECT mode FROM pg_locks WHERE pid = pg_backend_pid() "
            "AND relation = 'pms_api_contact_reveal'::regclass"
        )
        return self.env.cr.fetchall()

    def test_a_count_is_committed_at_once(self):
        self.addCleanup(self._forget)
        with self._as_a_server():
            self.assertTrue(self._reveal())
        # Another connection sees it and takes its lock without waiting
        other = self._connection()
        other.execute(
            "SELECT masked FROM pms_api_contact_reveal "
            "WHERE user_id = %s AND hour = %s AND contact = %s FOR UPDATE NOWAIT",
            (self.user.id, HOUR, self.reference),
        )
        self.assertEqual(other.fetchall(), [(False,)])
        other.rollback()
        self.assertEqual(self._locks(), [])

    def test_a_count_of_the_same_contact_meanwhile_is_seen(self):
        """Two requests that show the same contact at once: the second one
        waits for the commit of the first, a few milliseconds, and counts it
        once without any error."""
        self.addCleanup(self._forget)
        other = self._connection()
        other.execute(
            "INSERT INTO pms_api_contact_reveal (user_id, hour, contact, masked) "
            "VALUES (%s, %s, %s, false)",
            (self.user.id, HOUR, self.reference),
        )
        committer = threading.Timer(0.3, other.commit)
        committer.start()
        self.addCleanup(committer.cancel)
        with patch.object(reveal_module._logger, "warning") as warning:
            with self._as_a_server():
                self.assertTrue(self._reveal())
        committer.join()
        self.assertFalse(warning.called, warning.call_args_list)
        other.execute(
            "SELECT masked FROM pms_api_contact_reveal "
            "WHERE user_id = %s AND hour = %s AND contact = %s",
            (self.user.id, HOUR, self.reference),
        )
        self.assertEqual(other.fetchall(), [(False,)])

    def test_a_lock_held_elsewhere_is_not_waited_for(self):
        """Another transaction that holds the count of the same contact, as a
        request stuck before its commit would, delays the request at most
        LOCK_TIMEOUT: the details are shown in full and nothing is counted."""
        self.patch(reveal_module, "LOCK_TIMEOUT", "200ms")
        other = self._connection()
        other.execute(
            "INSERT INTO pms_api_contact_reveal (user_id, hour, contact, masked) "
            "VALUES (%s, %s, %s, false)",
            (self.user.id, HOUR, self.reference),
        )
        # Should the count wait anyway, the test fails instead of hanging
        cursors = []
        cursor = self.registry.cursor

        def watched():
            cursors.append(cursor())
            return cursors[-1]

        def cancel():
            for cr in cursors:
                if not cr._closed:
                    cr._cnx.cancel()

        self.patch(self.registry, "cursor", watched)
        watchdog = threading.Timer(10, cancel)
        watchdog.start()
        self.addCleanup(watchdog.cancel)
        with self.assertLogs(LOGGER, "WARNING") as logs, self._as_a_server():
            self.assertTrue(self._reveal())
        watchdog.cancel()
        self.assertEqual(
            logs.output,
            [
                f"WARNING:{LOGGER}:contact reveal quota not counted: "
                f"user={self.user.id} contact={self.reference} "
                "error=LockNotAvailable"
            ],
        )
        self.assertEqual(len(cursors), 1)
        self.assertEqual(self._locks(), [])
        other.rollback()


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

    def setUp(self):
        super().setUp()
        enter_test_mode(self)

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
