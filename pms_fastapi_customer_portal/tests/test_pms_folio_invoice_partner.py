import datetime

from odoo import fields
from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestPmsFolioInvoicePartner(TransactionCase):
    """The invoice partner of a folio is the invoice contact of its nights
    and services, except those invoiced to the agency."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        availability_plan = cls.env["pms.availability.plan"].create(
            {"name": "Invoice partner plan"}
        )
        pricelist = cls.env["product.pricelist"].create(
            {
                "name": "Invoice partner pricelist",
                "availability_plan_id": availability_plan.id,
            }
        )
        company = cls.env["res.company"].create({"name": "Invoice partner company"})
        cls.property = cls.env["pms.property"].create(
            {
                "name": "Hotel Invoice Partner",
                "company_id": company.id,
                "default_pricelist_id": pricelist.id,
            }
        )
        room_type_class = cls.env["pms.room.type.class"].create(
            {"name": "Invoice partner class", "default_code": "IPC"}
        )
        cls.room_type = cls.env["pms.room.type"].create(
            {
                "pms_property_ids": [cls.property.id],
                "name": "Double Invoice Partner",
                "default_code": "DIP",
                "class_id": room_type_class.id,
                "list_price": 50.0,
            }
        )
        for number in range(1, 5):
            cls.env["pms.room"].create(
                {
                    "pms_property_id": cls.property.id,
                    "name": f"DIP{number}",
                    "room_type_id": cls.room_type.id,
                    "capacity": 2,
                }
            )
        cls.direct = cls.env["pms.sale.channel"].create(
            {"name": "Invoice partner direct", "channel_type": "direct"}
        )
        cls.agency_channel = cls.env["pms.sale.channel"].create(
            {"name": "Invoice partner agency", "channel_type": "indirect"}
        )
        cls.agency = cls.env["res.partner"].create(
            {
                "name": "Invoice partner agency",
                "is_agency": True,
                "invoice_to_agency": "always",
                "sale_channel_id": cls.agency_channel.id,
            }
        )
        cls.holder = cls.env["res.partner"].create({"name": "Folio holder"})
        cls.company_a = cls.env["res.partner"].create(
            {"name": "Company A", "is_company": True}
        )
        cls.company_b = cls.env["res.partner"].create(
            {"name": "Company B", "is_company": True}
        )
        cls.parking = cls.env["product.product"].create(
            {"name": "Invoice partner parking", "list_price": 10.0, "per_day": False}
        )

    def _create_folio(self, agency=None):
        values = {
            "pms_property_id": self.property.id,
            "partner_id": self.holder.id,
            "partner_name": self.holder.name,
        }
        if agency:
            values["agency_id"] = agency.id
        return self.env["pms.folio"].create(values)

    def _add_reservation(self, folio, offset=3, line_channels=(None, None)):
        """A reservation of one night per item of ``line_channels``, each
        night sold through that channel, or the reservation one if None."""
        checkin = fields.Date.today() + datetime.timedelta(days=offset)
        lines = []
        for night, channel in enumerate(line_channels):
            line = {"date": checkin + datetime.timedelta(days=night)}
            if channel:
                line["sale_channel_id"] = channel.id
            lines.append((0, 0, line))
        values = {
            "folio_id": folio.id,
            "room_type_id": self.room_type.id,
            "partner_id": self.holder.id,
            "adults": 2,
            "reservation_line_ids": lines,
            "sale_channel_origin_id": (
                self.agency_channel if folio.agency_id else self.direct
            ).id,
        }
        return self.env["pms.reservation"].create(values)

    def _add_service(self, reservation, channel=None):
        values = {"reservation_id": reservation.id, "product_id": self.parking.id}
        if channel:
            values["sale_channel_origin_id"] = channel.id
        return self.env["pms.service"].create(values)

    def _add_folio_service(self, folio, channel=None):
        """A service of the folio itself, out of any reservation."""
        values = {
            "folio_id": folio.id,
            "product_id": self.parking.id,
            "is_board_service": False,
        }
        if channel:
            values["sale_channel_origin_id"] = channel.id
        return self.env["pms.service"].create(values)

    def _sale_lines(self, records):
        """The sale lines invoiced for the given nights or services."""
        if records._name == "pms.reservation.line":
            return records.mapped("sale_line_ids")
        return records.mapped("sale_line_ids").filtered(
            lambda line: not line.display_type
        )

    def _assert_invoiced_to(self, records, partner):
        self.env.flush_all()
        self.assertTrue(records)
        self.assertEqual(records.mapped("default_invoice_to"), partner)
        sale_lines = self._sale_lines(records)
        self.assertTrue(sale_lines)
        self.assertEqual(sale_lines.mapped("default_invoice_to"), partner)

    def test_nights_and_services_are_invoiced_to_the_invoice_partner(self):
        folio = self._create_folio()
        reservation = self._add_reservation(folio)
        service = self._add_service(reservation)
        nights = reservation.reservation_line_ids
        self.assertFalse(nights.mapped("default_invoice_to"))
        self.assertFalse(service.default_invoice_to)

        folio.invoice_partner_id = self.company_a

        self.assertEqual(folio.invoice_partner_id, self.company_a)
        self._assert_invoiced_to(nights, self.company_a)
        self._assert_invoiced_to(service, self.company_a)

        folio.invoice_partner_id = self.company_b

        self._assert_invoiced_to(nights, self.company_b)
        self._assert_invoiced_to(service, self.company_b)

    def test_clearing_the_invoice_partner_keeps_the_invoice_contacts(self):
        """The sale lines keep their invoice contact when their nights lose
        theirs, so clearing the folio invoice partner changes nothing."""
        folio = self._create_folio()
        reservation = self._add_reservation(folio)
        service = self._add_service(reservation)
        folio.invoice_partner_id = self.company_a

        folio.invoice_partner_id = False

        self.assertFalse(folio.invoice_partner_id)
        self._assert_invoiced_to(reservation.reservation_line_ids, self.company_a)
        self._assert_invoiced_to(service, self.company_a)
        later = self._add_reservation(folio, offset=10)
        self.assertFalse(later.reservation_line_ids.mapped("default_invoice_to"))

    def test_nights_and_services_of_the_agency_are_skipped(self):
        folio = self._create_folio(agency=self.agency)
        reservation = self._add_reservation(folio, line_channels=(None, self.direct))
        agency_night = reservation.reservation_line_ids.filtered(
            lambda line: line.sale_channel_id == self.agency_channel
        )
        direct_night = reservation.reservation_line_ids - agency_night
        agency_service = self._add_service(reservation)
        direct_service = self._add_service(reservation, channel=self.direct)
        self.assertEqual(agency_night.default_invoice_to, self.agency)
        self.assertEqual(agency_service.default_invoice_to, self.agency)

        folio.invoice_partner_id = self.company_a

        self._assert_invoiced_to(agency_night, self.agency)
        self._assert_invoiced_to(agency_service, self.agency)
        self._assert_invoiced_to(direct_night, self.company_a)
        self._assert_invoiced_to(direct_service, self.company_a)

    def test_nights_and_services_added_later_take_the_invoice_partner(self):
        folio = self._create_folio()
        self._add_reservation(folio)
        folio.invoice_partner_id = self.company_a

        reservation = self._add_reservation(folio, offset=10)
        service = self._add_service(reservation)

        self._assert_invoiced_to(reservation.reservation_line_ids, self.company_a)
        self._assert_invoiced_to(service, self.company_a)

    def test_agency_nights_added_later_are_still_invoiced_to_the_agency(self):
        folio = self._create_folio(agency=self.agency)
        folio.invoice_partner_id = self.company_a

        reservation = self._add_reservation(folio, line_channels=(None, self.direct))
        agency_night = reservation.reservation_line_ids.filtered(
            lambda line: line.sale_channel_id == self.agency_channel
        )
        agency_service = self._add_service(reservation)
        direct_service = self._add_service(reservation, channel=self.direct)

        self._assert_invoiced_to(agency_night, self.agency)
        self._assert_invoiced_to(agency_service, self.agency)
        self._assert_invoiced_to(
            reservation.reservation_line_ids - agency_night, self.company_a
        )
        self._assert_invoiced_to(direct_service, self.company_a)

    def test_folio_without_invoice_partner_keeps_the_default_invoice_contacts(self):
        """Without an invoice partner the nights and services get the
        invoice contact the PMS gives them: the agency or none."""
        folio = self._create_folio()
        reservation = self._add_reservation(folio)
        service = self._add_service(reservation)
        agency_folio = self._create_folio(agency=self.agency)
        agency_reservation = self._add_reservation(agency_folio, offset=10)
        agency_service = self._add_service(agency_reservation)
        self.env.flush_all()

        self.assertFalse(reservation.reservation_line_ids.mapped("default_invoice_to"))
        self.assertFalse(service.default_invoice_to)
        self.assertEqual(
            agency_reservation.reservation_line_ids.mapped("default_invoice_to"),
            self.agency,
        )
        self.assertEqual(agency_service.default_invoice_to, self.agency)

    def test_folio_services_are_invoiced_to_the_invoice_partner(self):
        """The PMS does not copy the invoice contact of a service of the folio
        itself to its sale line, as it does for those of a reservation."""
        folio = self._create_folio()
        self._add_reservation(folio)
        service = self._add_folio_service(folio)
        self.env.flush_all()
        self.assertTrue(self._sale_lines(service))
        self.assertFalse(self._sale_lines(service).mapped("default_invoice_to"))

        folio.invoice_partner_id = self.company_a

        self._assert_invoiced_to(service, self.company_a)

        folio.invoice_partner_id = self.company_b

        self._assert_invoiced_to(service, self.company_b)

    def test_folio_services_added_later_take_the_invoice_partner(self):
        folio = self._create_folio()
        self._add_reservation(folio)
        folio.invoice_partner_id = self.company_a

        service = self._add_folio_service(folio)

        self._assert_invoiced_to(service, self.company_a)

    def test_folio_services_of_the_agency_are_skipped(self):
        folio = self._create_folio(agency=self.agency)
        self._add_reservation(folio)
        agency_service = self._add_folio_service(folio, channel=self.agency_channel)
        direct_service = self._add_folio_service(folio, channel=self.direct)
        self.assertEqual(agency_service.default_invoice_to, self.agency)

        folio.invoice_partner_id = self.company_a

        self._assert_invoiced_to(agency_service, self.agency)
        self._assert_invoiced_to(direct_service, self.company_a)

    def test_folio_without_invoice_partner_keeps_its_folio_services_sale_lines(self):
        """Without an invoice partner the sale line of a service of the folio
        itself gets no invoice contact, even if the service has one."""
        folio = self._create_folio()
        self._add_reservation(folio)
        service = self._add_folio_service(folio)
        staff_service = self._add_folio_service(folio)

        staff_service.default_invoice_to = self.company_a
        self.env.flush_all()

        self.assertFalse(service.default_invoice_to)
        self.assertTrue(self._sale_lines(service | staff_service))
        self.assertFalse(
            self._sale_lines(service | staff_service).mapped("default_invoice_to")
        )

    def test_the_invoice_partner_is_added_to_the_billing_addresses(self):
        """The staff invoice wizard and the automatic invoicing offer the
        billing addresses of the folio: none of them is lost."""
        folio = self._create_folio()
        self._add_reservation(folio)
        self.assertEqual(folio.partner_invoice_ids, self.holder)

        folio.invoice_partner_id = self.company_a
        folio.invoice_partner_id = self.company_b
        folio.invoice_partner_id = self.holder

        self.assertEqual(
            folio.partner_invoice_ids, self.holder | self.company_a | self.company_b
        )

    def test_a_contact_of_other_properties_is_not_a_billing_address(self):
        """The billing addresses only take contacts of the property of the
        folio, and writing another one fails. It is invoiced all the same."""
        other_property = self.env["pms.property"].create(
            {
                "name": "Hotel Elsewhere",
                "company_id": self.property.company_id.id,
                "default_pricelist_id": self.property.default_pricelist_id.id,
            }
        )
        self.company_a.pms_property_ids = other_property
        self.company_b.pms_property_ids = other_property | self.property
        folio = self._create_folio()
        reservation = self._add_reservation(folio)

        folio.invoice_partner_id = self.company_a

        self._assert_invoiced_to(reservation.reservation_line_ids, self.company_a)
        self.assertEqual(folio.partner_invoice_ids, self.holder)

        folio.invoice_partner_id = self.company_b

        self.assertEqual(folio.partner_invoice_ids, self.holder | self.company_b)

    def test_a_change_of_invoice_partner_is_tracked(self):
        folio = self._create_folio()
        self._add_reservation(folio)
        # A change is tracked against the values at the start of the
        # transaction: end the one that creates the folio.
        self.env.flush_all()
        self.env.cr.precommit.run()

        folio.invoice_partner_id = self.company_a
        self.env.flush_all()
        self.env.cr.precommit.run()

        tracking = self.env["mail.tracking.value"].search(
            [
                ("mail_message_id.model", "=", "pms.folio"),
                ("mail_message_id.res_id", "=", folio.id),
                ("field.name", "=", "invoice_partner_id"),
            ]
        )
        self.assertEqual(len(tracking), 1)
        self.assertEqual(tracking.new_value_integer, self.company_a.id)
