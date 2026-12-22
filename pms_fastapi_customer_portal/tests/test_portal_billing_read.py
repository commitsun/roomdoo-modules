from fastapi import status

from .common import CommonTestPortalBilling

BILLING_KEYS = {"available", "lock", "recipients", "recipientId"}


class TestPortalBillingRead(CommonTestPortalBilling):
    """Who the folio may be invoiced to. Laura is its holder."""

    def _assert_billing(self, response):
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        body = response.json()
        self.assertEqual(set(body), BILLING_KEYS)
        return body

    def test_nothing_saved(self):
        body = self._assert_billing(self._get_billing())

        self.assertEqual(
            body,
            {
                "available": True,
                "lock": None,
                "recipients": [
                    {
                        "id": f"partner:{self.partner.id}",
                        "name": self.partner.name,
                        "selectable": False,
                    }
                ],
                "recipientId": None,
            },
        )

    # People listed

    def _set_client(self, folio, partner):
        folio.reservation_ids.write(
            {"partner_id": partner.id, "partner_name": partner.name}
        )

    def test_people_are_listed_in_order(self):
        """The holder, the guests and the clients of the reservations, and
        then the companies and people added from the portal."""
        self._set_client(self.folio, self._create_person("Carla", "Client"))
        self._add_recipient("Asociados Lda", self._create_person("Real", "Name"))
        self._patch_guest(self.guest, firstname="Ann", lastname="Lee")
        self._patch_guest(self.other_guest, firstname="Bob", lastname="Ray")

        self.assertEqual(
            [name for name, _selectable in self._recipients()],
            [self.partner.name, "Ann Lee", "Bob Ray", "Carla Client", "Asociados Lda"],
        )

    def test_guest_without_name_is_not_listed(self):
        self._patch_guest(self.guest, email="someone@example.com")

        self.assertEqual(self._recipients(), [(self.partner.name, False)])

    def test_folio_without_people(self):
        folio = self._create_folio(
            [(self.single, 3, 1, 1, 0)],
            partner=self.env["res.partner"],
            folio_values={"partner_name": "Walk-in Guest"},
        )

        body = self._assert_billing(self._get_billing(folio))

        self.assertTrue(body["available"])
        self.assertEqual(body["recipients"], [])

    def test_people_of_a_cancelled_reservation_are_not_listed(self):
        folio = self._create_folio(
            [(self.double, 3, 2, 1, 0), (self.single, 3, 2, 1, 0)]
        )
        cancelled = folio.reservation_ids[1]
        cancelled.write(
            {
                "partner_id": self._create_person("Carla", "Client").id,
                "partner_name": "Carla Client",
            }
        )
        cancelled.checkin_partner_ids.write({"firstname": "Ann", "lastname": "Lee"})
        cancelled.action_cancel()

        self.assertEqual(self._recipients(folio), [(self.partner.name, False)])

    def test_agencies_are_not_listed(self):
        channel = self.env["pms.sale.channel"].create(
            {"name": "Portal agency", "channel_type": "indirect"}
        )
        agency = self.env["res.partner"].create(
            {
                "name": "Some agency",
                "is_agency": True,
                "sale_channel_id": channel.id,
                "vat": "PT501964843",
            }
        )
        self._set_client(self.folio, agency)

        self.assertEqual(self._recipients(), [(self.partner.name, False)])

    def test_replaced_holder_is_not_listed(self):
        """The billing addresses and the contact of the reservations still are
        the old holder."""
        self.folio.partner_id = self._create_person("Ana", "Silva")

        self.assertIn(self.partner, self.folio.partner_invoice_ids)
        self.assertEqual(self.folio.reservation_ids.partner_id, self.partner)
        self.assertEqual(self._recipients(), [("Ana Silva", False)])

    def test_a_contact_is_listed_once(self):
        """A guest linked to the holder keeps the name of the holder."""
        self.guest.write(
            {"partner_id": self.partner.id, "firstname": "Lau", "lastname": "G"}
        )

        self.assertEqual(self._recipients(), [(self.partner.name, False)])

    def test_a_name_is_listed_once(self):
        """Only names are shown, so two equal ones could not be told apart."""
        self.folio.partner_id = self._create_person("Laura", "García")
        self._check_in(self.guest, " LAURA", "Garcia ", "501964843")

        self.assertEqual(self._recipients(), [("Laura García", True)])

    # People that can be chosen

    def test_person_with_a_vat_can_be_chosen(self):
        self.folio.partner_id = self._create_person("Ana", "Silva", vat="PT501964843")

        self.assertEqual(self._recipients(), [("Ana Silva", True)])

    def test_person_with_the_identity_document_of_its_vat_can_be_chosen(self):
        for category, selectable in ((self.tax_card, True), (self.travel_card, False)):
            with self.subTest(category=category.name):
                self.folio.partner_id = self._create_person(
                    "Ana", "Silva", id_numbers=self._id_number(category, "501964843")
                )

                self.assertEqual(self._recipients(), [("Ana Silva", selectable)])

    def test_guest_can_be_chosen_once_its_check_in_has_the_document(self):
        self._patch_guest(self.guest, firstname="Ann", lastname="Lee")
        self.assertIn(("Ann Lee", False), self._recipients())

        self._check_in(self.guest, "Ann", "Lee", "501964843")

        self.assertIn(("Ann Lee", True), self._recipients())

    def test_guest_with_another_document_cannot_be_chosen(self):
        self._check_in(self.guest, "Ann", "Lee", "P111", self.travel_card)

        self.assertIn(("Ann Lee", False), self._recipients())

    def _assert_answered_alike(self, steps):
        """Run the steps of two guests, the first one with a new document and
        the second one with the document of a contact, and compare the line of
        each one after every step."""
        self._create_person(
            "Mallory", "Stranger", id_numbers=self._id_number(self.tax_card, "HELD1")
        )
        for step in steps:
            step(self.guest, "Ann", "FREE1")
            step(self.other_guest, "Bob", "HELD1")
            lines = dict(self._recipients())
            self.assertEqual(lines["Ann Lee"], lines["Bob Lee"])
            self.assertNotIn("Mallory", str(lines))
        self.assertTrue(self.guest.partner_id)

    def test_document_of_a_contact_is_answered_as_a_new_one(self):
        """The check-in leaves the guest without contact when its document
        belongs to one, which the list must not tell."""
        self._assert_answered_alike(
            [lambda guest, name, number: self._check_in(guest, name, "Lee", number)]
        )
        self.assertFalse(self.other_guest.partner_id)

    def test_document_replaced_later_is_answered_as_a_new_one(self):
        """The contact of a guest keeps the document it was created with, so
        a guest left without contact must not stop being chosen either."""

        def replace_document(guest, name, _number):
            self._check_in(guest, name, "Lee", f"P-{name}", self.travel_card)

        self._assert_answered_alike(
            [
                lambda guest, name, number: self._check_in(guest, name, "Lee", number),
                replace_document,
            ]
        )

    def test_document_of_the_holder_is_answered_as_a_new_one(self):
        """The document of a guest is copied to its contact, here the holder,
        unless another contact has it."""
        self._create_person(
            "Mallory", "Stranger", id_numbers=self._id_number(self.tax_card, "HELD1")
        )
        for number in ("FREE1", "HELD1"):
            with self.subTest(number=number):
                holder = self._create_person("Ana", "Silva")
                self.folio.partner_id = holder
                self.guest.partner_id = holder
                self.guest.portal_vat_document = False

                self._check_in(self.guest, "Ana", "Silva", number)

                self.assertEqual(self._recipients(), [("Ana Silva", True)])

    # Companies and people added from the portal

    def test_added_company_is_shown_as_typed(self):
        """Never with the name of its contact, which may be an existing one."""
        contact = self.env["res.partner"].create(
            {"name": "Real Holder SA", "is_company": True, "vat": "PT501964843"}
        )
        added = self._add_recipient("Asociados Lda", contact)

        body = self._assert_billing(self._get_billing())

        self.assertEqual(
            body["recipients"][-1],
            {"id": f"added:{added.id}", "name": "Asociados Lda", "selectable": True},
        )
        self.assertNotIn("Real Holder", str(body))

    def test_added_company_of_another_folio_is_not_listed(self):
        folio = self._create_folio([(self.single, 3, 1, 1, 0)])
        self._add_recipient("Asociados Lda", self.partner, folio)

        self.assertEqual(self._recipients(), [(self.partner.name, False)])

    def test_added_person_hides_the_one_that_cannot_be_chosen(self):
        self._add_recipient(self.partner.name.upper(), self.partner)

        self.assertEqual(self._recipients(), [(self.partner.name.upper(), True)])

    def test_added_person_keeps_the_one_that_can_be_chosen(self):
        self.partner.vat = "PT501964843"
        self._add_recipient(self.partner.name, self.partner)

        self.assertEqual(self._recipients(), [(self.partner.name, True)] * 2)

    # Line saved

    def test_saved_line(self):
        added = self._add_recipient("Asociados Lda", self.partner)
        self.folio.portal_invoice_recipient = f"added:{added.id}"

        self.assertEqual(self._get_billing().json()["recipientId"], f"added:{added.id}")

    def test_saved_line_no_longer_listed(self):
        self.folio.portal_invoice_recipient = "partner:0"

        self.assertIsNone(self._get_billing().json()["recipientId"])

    # Lock

    def test_locked_once_a_guest_checks_out(self):
        self.folio.reservation_ids.write({"state": "done"})

        body = self._assert_billing(self._get_billing())

        self.assertEqual(body["lock"], "checkedOut")
        self.assertTrue(body["available"])

    def _invoice(self, sale_line):
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE folio_sale_line SET qty_invoiced = 1 WHERE id = %s",
            (sale_line.id,),
        )

    def test_locked_once_a_line_is_invoiced(self):
        night_line = self.folio.sale_line_ids.filtered(
            lambda line: not line.display_type
        )[:1]

        self._invoice(night_line)
        body = self._assert_billing(self._get_billing())

        self.assertEqual(body["lock"], "invoiced")

    def test_down_payments_and_sections_do_not_lock(self):
        section = self.folio.sale_line_ids.filtered("display_type")[:1]
        down_payment = self.env["folio.sale.line"].create(
            {
                "folio_id": self.folio.id,
                "name": "Down payment",
                "is_downpayment": True,
                "price_unit": 0.0,
                "product_uom_qty": 0.0,
            }
        )
        self.assertTrue(section)

        self._invoice(section)
        self._invoice(down_payment)
        body = self._assert_billing(self._get_billing())

        self.assertIsNone(body["lock"])

    def test_agency_invoiced_folio_is_not_available(self):
        self.folio.portal_invoice_recipient = f"partner:{self.partner.id}"
        self.folio.reservation_ids.write({"state": "done"})
        self.folio.invoice_to_agency = True

        body = self._assert_billing(self._get_billing())

        self.assertEqual(
            body,
            {"available": False, "lock": None, "recipients": [], "recipientId": None},
        )


class TestPortalFiscalDocumentTypes(CommonTestPortalBilling):
    def test_types_of_the_staff_api(self):
        staff_types = self.env[
            "pms_api_contact.contact_fiscal_document_type_router.helper"
        ].get_fiscal_document_types()

        response = self._get(f"/portal/{self.folio.access_token}/fiscal-document-types")

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.text)
        self.assertEqual(
            response.json(), {"items": [{"code": code} for code in staff_types]}
        )
        self.assertIn({"code": "vat"}, response.json()["items"])
