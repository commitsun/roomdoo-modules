# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from odoo.tests import tagged

from .test_ari_channel_caps import ChannexCapsCase


@tagged("post_install", "-at_install")
class TestChannexInventoryAgencies(ChannexCapsCase):
    def test_an_agency_mapped_to_a_channel_is_listed(self):
        agencies = self.pms_property._channel_inventory_agencies()

        self.assertEqual(agencies, self.agency)

    def test_a_channel_without_agency_adds_nothing(self):
        self._map_channel("chn-2", "Expedia", self.env["res.partner"])

        agencies = self.pms_property._channel_inventory_agencies()

        self.assertEqual(agencies, self.agency)

    def test_two_channels_of_one_agency_list_it_once(self):
        self._map_channel("chn-2", "BookingCom", self.agency)

        agencies = self.pms_property._channel_inventory_agencies()

        self.assertEqual(agencies, self.agency)

    def test_an_archived_channel_adds_nothing(self):
        self.channel.active = False

        agencies = self.pms_property._channel_inventory_agencies()

        self.assertFalse(agencies)

    def test_a_property_without_channels_lists_none(self):
        other_property = self.env["pms.property"].create(
            {
                "name": "Other property",
                "company_id": self.company.id,
                "default_pricelist_id": self.pricelist.id,
            }
        )

        agencies = other_property._channel_inventory_agencies()

        self.assertFalse(agencies)
