# Copyright 2026 Commit [Sun]
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import datetime

from odoo.exceptions import AccessDenied
from odoo.tests import tagged

from odoo.addons.base_rest.controllers.main import _PseudoCollection
from odoo.addons.component.core import WorkContext
from odoo.addons.pms.tests.common import TestPms

from ..pms_api_rest_utils import (
    pms_api_check_access,
    pms_api_check_access_each,
    pms_api_check_property,
    pms_api_property_domain,
)


@tagged("post_install", "-at_install")
class TestApiPropertyScope(TestPms):
    """A user of one property cannot reach the records of another one through
    ids, a property left empty or a count, and a hint or a wildcard is not
    looked up as a tax or document number."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(user=cls.env["res.users"].browse(1))
        cls.pms_property2 = cls.env["pms.property"].create(
            {
                "name": "Property 2",
                "company_id": cls.company1.id,
                "default_pricelist_id": cls.pricelist1.id,
            }
        )
        cls.env.user.write(
            {
                "pms_property_ids": [(4, cls.pms_property1.id)],
                "pms_property_id": cls.pms_property1.id,
            }
        )
        cls.env.user.pms_property_ids = [(3, cls.pms_property2.id)]
        partner = cls.env["res.partner"].create({"name": "Scope booker"})
        channel = cls.env["pms.sale.channel"].create(
            {"name": "Scope door", "channel_type": "direct"}
        )
        checkin = datetime.date.today() + datetime.timedelta(days=10)
        cls.reservation_by_property = {}
        for pms_property in (cls.pms_property1, cls.pms_property2):
            room_type = cls.env["pms.room.type"].create(
                {
                    "pms_property_ids": [pms_property.id],
                    "name": f"Scope {pms_property.id}",
                    "default_code": f"SC{pms_property.id}",
                    "class_id": cls.room_type_class1.id,
                    "list_price": 50,
                }
            )
            room = cls.env["pms.room"].create(
                {
                    "pms_property_id": pms_property.id,
                    "name": f"Scope room {pms_property.id}",
                    "room_type_id": room_type.id,
                    "capacity": 2,
                }
            )
            cls.reservation_by_property[pms_property] = cls.env[
                "pms.reservation"
            ].create(
                {
                    "pms_property_id": pms_property.id,
                    "checkin": checkin,
                    "checkout": checkin + datetime.timedelta(days=2),
                    "adults": 1,
                    "room_type_id": room_type.id,
                    "preferred_room_id": room.id,
                    "partner_id": partner.id,
                    "sale_channel_origin_id": channel.id,
                }
            )
        cls.own = cls.reservation_by_property[cls.pms_property1]
        cls.foreign = cls.reservation_by_property[cls.pms_property2]
        cls.vat_holder = cls.env["res.partner"].create(
            {"name": "Scope VAT holder", "is_company": True, "vat": "ESA12345674"}
        )

    def _service(self, usage):
        collection = _PseudoCollection("pms.services", self.env)
        work = WorkContext(
            model_name="rest.service.registration", collection=collection
        )
        return work.component(usage=usage)

    def _reservation_param(self, **values):
        return self.env.datamodels["pms.reservation.search.param"](**values)

    # Access helpers

    def test_one_allowed_record_no_longer_carries_the_others(self):
        both = self.own | self.foreign
        # The set check lets both through, as it always did...
        pms_api_check_access(user=self.env.user, records=both)
        # ...the check of ids chosen by the caller does not.
        with self.assertRaises(AccessDenied):
            pms_api_check_access_each(user=self.env.user, records=both)
        pms_api_check_access_each(user=self.env.user, records=self.own)

    def test_a_property_of_somebody_else_is_refused_before_searching(self):
        with self.assertRaises(AccessDenied):
            pms_api_check_property(self.env.user, self.pms_property2.id)
        pms_api_check_property(self.env.user, self.pms_property1.id)
        # Nothing to check: no property, or one that does not exist.
        pms_api_check_property(self.env.user, False)
        pms_api_check_property(self.env.user, 0)

    def test_the_property_domain_keeps_the_user_properties(self):
        found = (
            self.env["pms.reservation"]
            .sudo()
            .search(
                pms_api_property_domain(self.env.user)
                + [("id", "in", (self.own | self.foreign).ids)]
            )
        )
        self.assertEqual(found, self.own)

    # GET /api/reservations

    def test_reservations_without_a_property_are_those_of_the_user(self):
        ids = (self.own | self.foreign).ids
        found = self._service("reservations").get_reservations(
            self._reservation_param(pmsPropertyId=None, ids=ids)
        )
        self.assertEqual([r.id for r in found], self.own.ids)

    def test_reservations_of_another_property_are_refused_even_empty(self):
        with self.assertRaises(AccessDenied):
            self._service("reservations").get_reservations(
                self._reservation_param(
                    pmsPropertyId=self.pms_property2.id, limit=1, offset=1000
                )
            )

    def test_reservations_of_the_user_property_are_served_as_before(self):
        found = self._service("reservations").get_reservations(
            self._reservation_param(
                pmsPropertyId=self.pms_property1.id, ids=self.own.ids
            )
        )
        self.assertEqual([r.id for r in found], self.own.ids)

    # GET /api/reservations/partner-as-host

    def _stays_as_host(self, **values):
        return self._service("reservations").get_reservations_for_partners_as_host(
            self.env.datamodels["pms.partner.search.param"](**values)
        )

    def _host(self, *reservations):
        host = self.env["res.partner"].create({"name": "Scope host"})
        for reservation in reservations:
            reservation.checkin_partner_ids[:1].partner_id = host
        return host

    def test_stays_as_host_are_those_at_the_user_properties(self):
        host = self._host(self.own, self.foreign)
        found = self._stays_as_host(id=host.id)
        self.assertEqual([r.id for r in found], self.own.ids)

    def test_stays_as_host_only_at_another_property_are_an_empty_list(self):
        host = self._host(self.foreign)
        self.assertEqual(self._stays_as_host(id=host.id), [])

    def test_stays_as_host_are_not_listed_without_a_contact(self):
        # Both properties have guests still without a contact.
        for reservation in (self.own, self.foreign):
            self.assertFalse(reservation.checkin_partner_ids[:1].partner_id)
        self.assertEqual(self._stays_as_host(), [])
        self.assertEqual(self._stays_as_host(id=None), [])

    def test_reservations_as_customer_are_still_those_of_the_user(self):
        found = self._service("reservations").get_reservations_for_partner_as_customer(
            self.env.datamodels["pms.partner.search.param"](id=self.own.partner_id.id)
        )
        # Both reservations have the same customer; the one of the user is left.
        self.assertEqual(self.own.partner_id, self.foreign.partner_id)
        self.assertEqual(len(found), 1)

    # Tax and document number lookups

    def test_a_full_tax_number_is_still_found(self):
        found = self._service("partners").get_partner_by_vat_number("A12345674")
        self.assertEqual(found.id, self.vat_holder.id)

    def test_wildcards_hints_and_short_terms_are_not_looked_up(self):
        service = self._service("partners")
        for term in ("%", "A%", "A1234567_", "***674", "674"):
            with self.subTest(term=term):
                self.assertFalse(service.get_partner_by_vat_number(term).id)

    def test_a_hinted_document_number_finds_nobody(self):
        category = self.env["res.partner.id_category"].search([], limit=1)
        found = self._service("partners").get_checkin_partner_by_partner_doc_number(
            category.id, "***5678"
        )
        self.assertEqual(found, [])
