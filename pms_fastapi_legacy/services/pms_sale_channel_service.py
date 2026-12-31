from typing import Annotated

from fastapi import Depends

from odoo import _, api, models
from odoo.exceptions import MissingError

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv

from ..dependencies import legacy_input
from ..pms_api_rest_utils import pms_api_check_access, url_image_pms_api_rest
from ..router import legacy_route
from ..schemas.pms_sale_channel import PmsSaleChannelInfo, PmsSaleChannelSearchParam

SERVICE = "pms.sale.channel.service"


@legacy_route("GET", ["/sale-channels/"], response_model=list[PmsSaleChannelInfo])
async def get_sale_channels(
    env: AuthenticatedEnv,
    sale_channel_search_param: Annotated[
        PmsSaleChannelSearchParam, Depends(legacy_input(PmsSaleChannelSearchParam))
    ],
):
    return env[SERVICE].get_sale_channels(sale_channel_search_param)


@legacy_route(
    "GET", ["/sale-channels/{sale_channel_id:int}"], response_model=PmsSaleChannelInfo
)
async def get_sale_channel(env: AuthenticatedEnv, sale_channel_id: int):
    return env[SERVICE].get_sale_channel(sale_channel_id)


class PmsSaleChannelService(models.AbstractModel):
    _name = "pms.sale.channel.service"
    _description = "Legacy PMS API service: sale-channels"

    @api.private
    def get_sale_channels(self, sale_channel_search_param):
        sale_channels_all_properties = (
            self.env["pms.sale.channel"]
            .sudo()
            .search([("pms_property_ids", "=", False)])
        )
        if sale_channel_search_param.pmsPropertyIds:
            sale_channels = set()
            for index, prop in enumerate(sale_channel_search_param.pmsPropertyIds):
                sale_channels_with_query_property = (
                    self.env["pms.sale.channel"]
                    .sudo()
                    .search([("pms_property_ids", "=", prop)])
                )
                if index == 0:
                    sale_channels = set(sale_channels_with_query_property.ids)
                else:
                    sale_channels = sale_channels.intersection(
                        set(sale_channels_with_query_property.ids)
                    )
            sale_channels_total = list(
                set(list(sale_channels) + sale_channels_all_properties.ids)
            )
        else:
            sale_channels_total = list(sale_channels_all_properties.ids)
        domain = [
            ("id", "in", sale_channels_total),
        ]
        if sale_channel_search_param.isOnLine:
            domain.append(("is_on_line", "=", sale_channel_search_param.isOnLine))

        result_sale_channels = []
        sale_channels = self.env["pms.sale.channel"].sudo().search(domain)
        pms_api_check_access(user=self.env.user, records=sale_channels)
        for sale_channel in sale_channels:
            result_sale_channels.append(
                PmsSaleChannelInfo(
                    id=sale_channel.id,
                    name=sale_channel.name if sale_channel.name else None,
                    channelType=sale_channel.channel_type
                    if sale_channel.channel_type
                    else None,
                    iconUrl=url_image_pms_api_rest(
                        "pms.sale.channel", sale_channel.id, "icon"
                    ),
                    isOnLine=sale_channel.is_on_line,
                )
            )
        return result_sale_channels

    @api.private
    def get_sale_channel(self, sale_channel_id):
        sale_channel = self.env["pms.sale.channel"].sudo().browse(sale_channel_id)
        if not sale_channel.exists():
            raise MissingError(_("Sale Channel not found"))
        pms_api_check_access(user=self.env.user, records=sale_channel)
        return PmsSaleChannelInfo(
            id=sale_channel.id,
            name=sale_channel.name if sale_channel else None,
        )
