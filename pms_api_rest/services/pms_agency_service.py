from odoo import _
from odoo.exceptions import MissingError, ValidationError

from odoo.addons.base_rest import restapi
from odoo.addons.base_rest_datamodel.restapi import Datamodel
from odoo.addons.component.core import Component

from ..pms_api_rest_utils import pms_api_check_access, url_image_pms_api_rest


class PmsAgencyService(Component):
    _inherit = "base.rest.service"
    _name = "pms.agency.service"
    _usage = "agencies"
    _collection = "pms.services"

    @restapi.method(
        [
            (
                [
                    "/",
                ],
                "GET",
            )
        ],
        input_param=Datamodel("pms.agency.search.param"),
        output_param=Datamodel("pms.agency.info", is_list=True),
        auth="jwt_api_pms",
    )
    def get_agencies(self, agencies_search_param):
        domain = [("is_agency", "=", True)]
        if agencies_search_param.otas:
            domain.append(("sale_channel_id.is_on_line", "=", True))
        if agencies_search_param.name:
            domain.append(("name", "like", agencies_search_param.name))
        if agencies_search_param.inventoryChannels:
            domain.append(
                (
                    "id",
                    "in",
                    self._inventory_channel_agencies(
                        agencies_search_param.pmsPropertyId
                    ).ids,
                )
            )
        result_agencies = []
        PmsAgencyInfo = self.env.datamodels["pms.agency.info"]
        agencies = self.env["res.partner"].sudo().search(domain)
        pms_api_check_access(user=self.env.user, records=agencies)
        for agency in agencies:
            # field defined in pms_bookai (optional module)
            exclude_payment_reminders = bool(
                getattr(agency, "bookai_exclude_payment_reminders", False)
            )
            result_agencies.append(
                PmsAgencyInfo(
                    id=agency.id,
                    name=agency.name,
                    imageUrl=url_image_pms_api_rest(
                        "res.partner", agency.id, "image_128"
                    ),
                    saleChannelId=agency.sale_channel_id.id,
                    excludePaymentReminders=exclude_payment_reminders,
                )
            )
        return result_agencies

    def _inventory_channel_agencies(self, pms_property_id):
        """Agencies whose own inventory rules reach the OTAs of the property."""
        if not pms_property_id:
            raise ValidationError(
                _("A property is needed to know which agencies take inventory.")
            )
        pms_property = self.env["pms.property"].sudo().browse(pms_property_id)
        if not pms_property.exists():
            raise MissingError(_("Property not found"))
        pms_api_check_access(user=self.env.user, records=pms_property)
        # Defined in connector_pms, an optional module: with no channel manager
        # installed, no agency takes inventory rules.
        channel_agencies = getattr(pms_property, "_channel_inventory_agencies", None)
        if channel_agencies is None:
            return self.env["res.partner"]
        return channel_agencies()

    @restapi.method(
        [
            (
                [
                    "/<int:agency_id>",
                ],
                "GET",
            )
        ],
        output_param=Datamodel("pms.agency.info", is_list=False),
        auth="jwt_api_pms",
    )
    def get_agency(self, agency_id):
        agency = (
            self.env["res.partner"]
            .sudo()
            .search(
                [
                    ("id", "=", agency_id),
                    ("is_agency", "=", True),
                ]
            )
        )
        if agency:
            pms_api_check_access(user=self.env.user, records=agency)
            PmsAgencieInfo = self.env.datamodels["pms.agency.info"]
            # field defined in pms_bookai (optional module)
            exclude_payment_reminders = bool(
                getattr(agency, "bookai_exclude_payment_reminders", False)
            )
            return PmsAgencieInfo(
                id=agency.id,
                name=agency.name if agency.name else None,
                imageUrl=url_image_pms_api_rest("res.partner", agency.id, "image_128"),
                saleChannelId=agency.sale_channel_id.id,
                excludePaymentReminders=exclude_payment_reminders,
            )
        else:
            raise MissingError(_("Agency not found"))
