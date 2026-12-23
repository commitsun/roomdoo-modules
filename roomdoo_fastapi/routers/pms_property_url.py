from fastapi import HTTPException
from pydantic import AnyHttpUrl

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv
from odoo.addons.pms_fastapi.models.fastapi_endpoint import pms_api_router
from odoo.addons.pms_fastapi.schemas.base import PmsBaseModel
from odoo.addons.roomdoo_fastapi.schemas.property_link import PropertyLink


def _property_links(env, property_id):
    """The property, if it is one of the user's, and the links the app lists
    for it."""
    # A property of somebody else, or one that does not exist, gets the usual
    # answer for a forbidden record before anything is read.
    PmsBaseModel.pms_api_check_property_access(env.user, [property_id])
    property_obj = env["pms.property"].sudo().browse(property_id)
    menus = property_obj.get_roomdoo_app_menu() + property_obj.get_roomdoo_support_url()
    if not env.user.has_group("base.group_user"):
        menus = menus.filtered(lambda r: not r.report_url)
    return property_obj, menus


@pms_api_router.get(
    "/pms-properties/{property_id}/links",
    response_model=list[PropertyLink],
    tags=["property"],
)
async def get_property_links(
    property_id: int,
    env: AuthenticatedEnv,
) -> list[PropertyLink]:
    """
    Returns a list of links of the property
    """
    _property_obj, menus = _property_links(env, property_id)
    return [PropertyLink.from_pms_property_menu(menu) for menu in menus]


@pms_api_router.get(
    "/pms-properties/{property_id}/links/{link_id}",
    responses={
        404: {
            "description": "Resource not found",
            "content": {"application/json": {"example": {"detail": "menu not found"}}},
        },
    },
    response_model=AnyHttpUrl,
    tags=["property"],
)
async def get_property_link_url(
    property_id: int,
    link_id: int,
    env: AuthenticatedEnv,
) -> AnyHttpUrl:
    """
    returns the final url for the given link id
    """
    property_obj, menus = _property_links(env, property_id)
    # Only a link the list gives for this property and this user: the others
    # would hand out what the list keeps from them, such as the reports link.
    menu = menus.filtered(lambda m: m.id == link_id)
    if not menu:
        raise HTTPException(
            status_code=404,
            detail="menu not found",
        )
    final_url = menu.sudo().generate_url(property_obj)
    return final_url
