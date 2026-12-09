from datetime import timedelta

from odoo import fields

from odoo.addons.pms_fastapi_customer_portal.tests.common import (
    CommonTestCustomerPortalApi,
)

PIN = "740283"
ITEM_KEYS = {
    "reservationId",
    "roomId",
    "roomName",
    "roomTypeName",
    "guestNames",
    "status",
    "activatesAt",
    "validUntil",
}
GUEST_FIRSTNAMES = ("David", "Laura", "Ann", "Mario")


def utc_iso(value):
    """An Odoo datetime, naive in UTC, as the API sends it."""
    return value.isoformat() + "Z"


class CommonTestPortalAccessCodes(CommonTestCustomerPortalApi):
    """The portal property with every room on the smart locks of a vendor.

    The lock codes are created in the state the vendor sync leaves them. The
    sync of the reservations is switched off: it would call the vendor.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.classPatch(
            type(cls.env["pms.reservation"]), "_enqueue_lock_sync", lambda self: None
        )
        cls._register_test_vendor_type()
        cls.vendor = cls.env["lock.vendor"].create(
            {
                "name": "Portal lock vendor",
                "vendor_type": "test",
                "pms_property_id": cls.property.id,
                "pin_confirm_key": "#",
            }
        )
        cls.rooms = cls.env["pms.room"].search(
            [("pms_property_id", "=", cls.property.id)]
        )
        cls.rooms.write({"lock_vendor_id": cls.vendor.id})
        cls.portal_user = cls.portal_app.user_id

    def setUp(self):
        super().setUp()
        self.previous_logs = self.env["lock.code.access.log"].search([])

    @classmethod
    def _register_test_vendor_type(cls):
        """Add a "test" vendor type for the test class only.

        The vendor types are added by the connector modules, which are not
        dependencies here."""
        field = cls.env["lock.vendor"]._fields["vendor_type"]
        option = ("test", "Test")
        if "test" not in dict(field.selection):
            field.selection.append(option)
            cls.addClassCleanup(field.selection.remove, option)

    def _complete_checkin(self, reservation, count=1):
        """Complete the check-in of the first ``count`` guests."""
        guests = reservation.checkin_partner_ids.sorted("id")[:count]
        for guest, firstname in zip(guests, GUEST_FIRSTNAMES, strict=False):
            guest.write({"firstname": firstname, "lastname": "Pacheco"})
            guest.write({"state": "precheckin"})
        return guests

    def _create_code(self, reservation, state="active", room=None, **values):
        """A lock code of the reservation in ``state``, in its room unless
        another one is given."""
        now = fields.Datetime.now()
        later = {
            "date_from": now + timedelta(days=1),
            "date_to": now + timedelta(days=3),
        }
        state_values = {
            "active": {},
            "scheduled": later,
            "pending": dict(later, vendor_grant_ref=False),
            "syncing": dict(later, vendor_grant_ref=False),
            "expired": {
                "date_from": now - timedelta(days=3),
                "date_to": now - timedelta(hours=1),
            },
            "failed": {"vendor_grant_ref": False, "failed": True},
            "cancelled": {"cancelled": True},
        }
        room = room or reservation.preferred_room_id
        self.assertTrue(room, "The fixture should assign a room")
        code = self.env["lock.code"].create(
            {
                "reservation_id": reservation.id,
                "room_id": room.id,
                "vendor_id": self.vendor.id,
                "vendor_grant_ref": f"grant-{reservation.id}-{room.id}",
                "pin": PIN,
                "date_from": now - timedelta(hours=1),
                "date_to": now + timedelta(days=2),
                **state_values[state],
                **values,
            }
        )
        if state == "syncing":
            # A sync job waiting for the job runner.
            code.with_context(queue_job__no_delay=False)._enqueue_sync("_sync_create")
        self.assertEqual(code.state, state)
        return code

    def _url(self, token, route="access-codes"):
        return f"/portal/{token}/{route}"

    def _get_access_codes(self, folio):
        """The access code items of the folio, checked to carry no PIN."""
        response = self._get(self._url(folio.access_token))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn(PIN, response.text)
        body = response.json()
        self.assertEqual(set(body), {"items"})
        for item in body["items"]:
            self.assertEqual(set(item), ITEM_KEYS)
        return body["items"]

    def _reveal(self, folio):
        response = self._request(
            "POST", self._url(folio.access_token, "access-codes/reveal")
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(set(body), {"items"})
        return body["items"]

    def _access_logs(self):
        """The PIN access logs written by the test."""
        return self.env["lock.code.access.log"].search([]) - self.previous_logs
