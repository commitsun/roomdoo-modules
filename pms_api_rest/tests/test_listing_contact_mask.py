# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import datetime

from odoo.exceptions import ValidationError
from odoo.tests import tagged

from odoo.addons.base_rest.controllers.main import _PseudoCollection
from odoo.addons.component.core import WorkContext
from odoo.addons.pms.tests.common import TestPms

from ..models.pms_api_listing_limits import (
    PARAM_MASK_CONTACT,
    PARAM_MASK_CONTACT_EXEMPT,
    PARAM_MASK_CONTACT_EXEMPT_ADDRESSES,
)


@tagged("post_install", "-at_install")
class TestListingContactMask(TestPms):
    """The folio lists are what can be read in bulk, so they only hint at the
    contact details of the guest; the folio itself still carries them. A hint
    that a client sends back is never stored nor written to."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(user=cls.env["res.users"].browse(1))
        cls.env.user.pms_property_ids = [(4, cls.pms_property1.id)]
        room_type = cls.env["pms.room.type"].create(
            {
                "pms_property_ids": [cls.pms_property1.id],
                "name": "Contact mask",
                "default_code": "CMK",
                "class_id": cls.room_type_class1.id,
                "list_price": 50,
            }
        )
        room = cls.env["pms.room"].create(
            {
                "pms_property_id": cls.pms_property1.id,
                "name": "Room M1",
                "room_type_id": room_type.id,
                "capacity": 2,
            }
        )
        channel = cls.env["pms.sale.channel"].create(
            {"name": "Mask door", "channel_type": "direct"}
        )
        cls.checkin = datetime.date.today() + datetime.timedelta(days=10)
        reservation = cls.env["pms.reservation"].create(
            {
                "pms_property_id": cls.pms_property1.id,
                "checkin": cls.checkin,
                "checkout": cls.checkin + datetime.timedelta(days=2),
                "adults": 1,
                "room_type_id": room_type.id,
                "preferred_room_id": room.id,
                "partner_name": "Mask booker",
                "sale_channel_origin_id": channel.id,
            }
        )
        cls.folio = reservation.folio_id
        cls.folio.write({"email": "booker@example.org", "mobile": "+34 600 123 789"})

    def _service(self, usage="folios"):
        collection = _PseudoCollection("pms.services", self.env)
        work = WorkContext(
            model_name="rest.service.registration", collection=collection
        )
        return work.component(usage=usage)

    def _set(self, key, value):
        self.env["ir.config_parameter"].sudo().set_param(key, value)

    def _listed(self):
        date_from = self.checkin - datetime.timedelta(days=1)
        param = self.env.datamodels["pms.folio.search.param"](
            pmsPropertyId=self.pms_property1.id,
            dateFrom=str(date_from),
            dateTo=str(date_from + datetime.timedelta(days=5)),
        )
        folios = {f.id: f for f in self._service().get_folios(param)}
        return folios[self.folio.id]

    def test_the_list_only_hints_at_the_contact(self):
        listed = self._listed()
        self.assertEqual(listed.partnerEmail, "bo***@example.org")
        self.assertEqual(listed.partnerPhone, "***789")

    def test_the_folio_itself_keeps_the_contact(self):
        folio = self._service().get_folio(self.folio.id)
        self.assertEqual(folio.partnerEmail, "booker@example.org")
        self.assertEqual(folio.partnerPhone, "+34 600 123 789")

    def test_the_switch_turns_it_off(self):
        self._set(PARAM_MASK_CONTACT, "0")
        listed = self._listed()
        self.assertEqual(listed.partnerEmail, "booker@example.org")
        self.assertEqual(listed.partnerPhone, "+34 600 123 789")

    def test_an_exempt_login_gets_the_contact(self):
        self._set(PARAM_MASK_CONTACT_EXEMPT, f"someone, {self.env.user.login}")
        self._set(PARAM_MASK_CONTACT_EXEMPT_ADDRESSES, "203.0.113.7")
        limits = type(self.env["pms.api.listing.limits"])
        self.patch(limits, "_client_address", lambda self: "203.0.113.7")
        listed = self._listed()
        self.assertEqual(listed.partnerEmail, "booker@example.org")
        self.assertEqual(listed.partnerPhone, "+34 600 123 789")

    def test_a_folio_without_contact_stays_empty(self):
        self.folio.write({"email": False, "mobile": False})
        listed = self._listed()
        self.assertFalse(listed.partnerEmail)
        self.assertFalse(listed.partnerPhone)

    def test_the_shapes_of_the_mask(self):
        limits = self.env["pms.api.listing.limits"]
        self.assertEqual(limits.mask_email("a@b.co"), "a***@b.co")
        self.assertEqual(limits.mask_email("not an address"), "***, ***, ***")
        self.assertEqual(
            limits.mask_email("one@x.org; two@y.org"), "on***@x.org, tw***@y.org"
        )
        self.assertFalse(limits.mask_email(False))
        self.assertEqual(limits.mask_phone("600 123 789"), "***789")
        self.assertEqual(limits.mask_phone("12"), "***")
        self.assertFalse(limits.mask_phone(""))

    def test_the_dashboard_list_only_hints_too(self):
        param = self.env.datamodels["pms.folio.search.param"](
            pmsPropertyId=self.pms_property1.id, limit=20, offset=0
        )
        received = self._service("dashboard").get_last_received_folios(param)
        listed = {f.id: f for f in received}[self.folio.id]
        self.assertEqual(listed.partnerEmail, "bo***@example.org")
        self.assertEqual(listed.partnerPhone, "***789")

    def test_a_hint_sent_back_is_not_stored_in_the_folio(self):
        info = self.env.datamodels["pms.folio.info"](
            partnerName="Mask booker",
            partnerEmail="bo***@example.org",
            partnerPhone="***789",
        )
        self._service().update_folio(self.folio.id, info)
        self.assertEqual(self.folio.email, "booker@example.org")
        self.assertEqual(self.folio.mobile, "+34 600 123 789")

    def test_a_new_contact_is_stored_next_to_a_hint(self):
        info = self.env.datamodels["pms.folio.info"](
            partnerEmail="new@example.org", partnerPhone="***789"
        )
        self._service().update_folio(self.folio.id, info)
        self.assertEqual(self.folio.email, "new@example.org")
        self.assertEqual(self.folio.mobile, "+34 600 123 789")

    def test_a_hint_sent_back_is_not_stored_in_the_reservation(self):
        reservation = self.folio.reservation_ids
        reservation.write({"email": "booker@example.org", "mobile": "600 123 789"})
        info = self.env.datamodels["pms.reservation.info"](
            partnerEmail="bo***@example.org", partnerPhone="***789"
        )
        self._service("reservations").update_reservation(reservation.id, info)
        self.assertEqual(reservation.email, "booker@example.org")
        self.assertEqual(reservation.mobile, "600 123 789")

    def test_hints_are_dropped_from_a_folio_and_its_reservations(self):
        infos = self.env.datamodels
        nested = infos["pms.reservation.info"](
            partnerEmail="bo***@example.org", partnerPhone="600 123 789"
        )
        folio = infos["pms.folio.info"](
            partnerEmail="new@example.org", partnerPhone="***789", reservations=[nested]
        )
        self.env["pms.api.listing.limits"].forget_masked_contact(folio, nested)
        self.assertEqual(folio.partnerEmail, "new@example.org")
        self.assertFalse(folio.partnerPhone)
        self.assertFalse(nested.partnerEmail)
        self.assertEqual(nested.partnerPhone, "600 123 789")

    def test_no_mail_goes_to_a_hint(self):
        info = self.env.datamodels["pms.mail.info"](
            mailType="confirm", emailAddresses=["bo***@example.org"]
        )
        with self.assertRaises(ValidationError):
            self._service().send_folio_mail(self.folio.id, info)

    def test_a_hint_is_not_stored_in_a_guest(self):
        info = self.env.datamodels["pms.checkin.partner.info"](
            firstname="Mask", email="bo***@example.org", mobile="600 123 789"
        )
        vals = self._service("reservations").mapping_checkin_partner_values(info)
        self.assertNotIn("email", vals)
        self.assertEqual(vals["mobile"], "600 123 789")

    def test_a_hint_is_not_stored_in_a_contact(self):
        info = self.env.datamodels["pms.partner.info"](
            firstname="Mask", email="new@example.org", mobile="***789"
        )
        vals = self._service("partners").mapping_partner_values(info)
        self.assertEqual(vals["email"], "new@example.org")
        self.assertNotIn("mobile", vals)

    def test_a_document_hint_is_not_stored_in_a_guest(self):
        info = self.env.datamodels["pms.checkin.partner.info"](
            firstname="Mask", documentNumber="***567", mobile="600 123 789"
        )
        vals = self._service("reservations").mapping_checkin_partner_values(info)
        self.assertNotIn("document_number", vals)
        self.assertEqual(vals["mobile"], "600 123 789")

    def test_a_vat_hint_is_not_stored_in_a_contact(self):
        info = self.env.datamodels["pms.partner.info"](
            firstname="Mask", isCompany=True, vatNumber="***678"
        )
        vals = self._service("partners").mapping_partner_values(info)
        self.assertNotIn("vat", vals)
        self.assertNotIn("aeat_identification", vals)
