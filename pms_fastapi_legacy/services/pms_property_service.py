import re

from odoo import api, models

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv

from ..pms_api_rest_utils import pms_api_check_access, url_image_pms_api_rest
from ..router import legacy_route
from ..schemas.pms_property import PmsPropertyCurrency, PmsPropertyInfo, RoomdooAppMenu
from ..schemas.res_users import PmsResUsersInfo

SERVICE = "pms.property.service"


@legacy_route("GET", ["/properties/"], response_model=list[PmsPropertyInfo])
async def get_properties(env: AuthenticatedEnv):
    return env[SERVICE].get_properties()


@legacy_route("GET", ["/properties/{property_id:int}"], response_model=PmsPropertyInfo)
async def get_property(env: AuthenticatedEnv, property_id: int):
    return env[SERVICE].get_property(property_id)


@legacy_route(
    "GET", ["/properties/{property_id:int}/users"], response_model=list[PmsResUsersInfo]
)
async def get_users(env: AuthenticatedEnv, property_id: int):
    return env[SERVICE].get_users(property_id)


class PmsPropertyService(models.AbstractModel):
    _name = "pms.property.service"
    _description = "Legacy PMS API service: properties"

    @api.private
    def get_properties(self):
        domain = [("user_ids", "in", [self.env.user.id])]
        result_properties = []
        properties = self.env["pms.property"].sudo().search(domain)
        pms_api_check_access(user=self.env.user, records=properties)
        for prop in properties:
            property_support_menu = prop.get_roomdoo_support_url()
            property_menus = prop.get_roomdoo_app_menu()
            state_name = False
            privacy_policy = False
            tokens_to_replace = re.compile("<.*?>")
            if prop.company_id.privacy_policy:
                privacy_policy = re.sub(
                    tokens_to_replace, "", prop.company_id.privacy_policy
                )
            if prop.state_id:
                state_name = (
                    self.env["res.country.state"]
                    .sudo()
                    .search([("id", "=", prop.state_id.id)])
                    .name
                )
            result_properties.append(
                PmsPropertyInfo(
                    id=prop.id,
                    name=prop.name,
                    defaultPricelistId=prop.default_pricelist_id.id,
                    colorOptionConfig=prop.color_option_config,
                    preReservationColor=prop.pre_reservation_color,
                    confirmedReservationColor=prop.confirmed_reservation_color,
                    paidReservationColor=prop.paid_reservation_color,
                    onBoardReservationColor=prop.on_board_reservation_color,
                    paidCheckinReservationColor=prop.paid_checkin_reservation_color,
                    outReservationColor=prop.out_reservation_color,
                    staffReservationColor=prop.staff_reservation_color,
                    toAssignReservationColor=prop.to_assign_reservation_color,
                    pendingPaymentReservationColor=prop.pending_payment_reservation_color,
                    overPaymentColor=prop.overpayment_reservation_color,
                    simpleOutColor=prop.simple_out_color,
                    simpleInColor=prop.simple_in_color,
                    simpleFutureColor=prop.simple_future_color,
                    warningToInvoiceColor=prop.warning_to_invoice_color,
                    language=prop.lang,
                    isOCRAvailable=True if prop.ocr_checkin_supplier else False,
                    hotelImageUrl=url_image_pms_api_rest(
                        "pms.property", prop.id, "hotel_image_pms_api_rest"
                    ),
                    street=prop.street if prop.street else None,
                    street2=prop.street2 if prop.street2 else None,
                    zip=prop.zip if prop.zip else None,
                    city=prop.city if prop.city else None,
                    stateName=state_name if state_name else None,
                    ineCategory=prop._get_api_ine_category() or None,
                    cardexWarning=prop.cardex_warning if prop.cardex_warning else None,
                    companyPrivacyPolicy=privacy_policy
                    if prop.company_id.privacy_policy
                    else None,
                    canDownloadIneReport=prop._can_download_api_ine_report(),
                    companyName=prop.company_id.name,
                    maxAmountSimplifiedInvoice=prop.max_amount_simplified_invoice
                    if prop.max_amount_simplified_invoice
                    else None,
                    supportUrl=RoomdooAppMenu(
                        label=property_support_menu.name,
                        id=property_support_menu.id,
                    ),
                    linksRoomdoo=[
                        RoomdooAppMenu(
                            label=menu.name,
                            id=menu.id,
                        )
                        for menu in property_menus
                    ],
                    currency=PmsPropertyCurrency(
                        id=prop.company_id.currency_id.id,
                        name=prop.company_id.currency_id.full_name,
                        code=prop.company_id.currency_id.name,
                    ),
                )
            )
        return result_properties

    @api.private
    def get_property(self, property_id):
        pms_property = (
            self.env["pms.property"].sudo().search([("id", "=", property_id)])
        )
        pms_api_check_access(user=self.env.user, records=pms_property)
        res = []
        if not pms_property:
            pass
        else:
            property_support_menu = pms_property.get_roomdoo_support_url()
            property_menus = pms_property.get_roomdoo_app_menu()
            state_name = False
            if pms_property.state_id:
                state_name = (
                    self.env["res.country.state"]
                    .sudo()
                    .search([("id", "=", pms_property.state_id.id)])
                    .name
                )
            tokens_to_replace = re.compile("<.*?>")
            privacy_policy = re.sub(
                tokens_to_replace, "", pms_property.company_id.privacy_policy
            )
            res = PmsPropertyInfo(
                id=pms_property.id,
                name=pms_property.name,
                company=pms_property.company_id.name,
                defaultPricelistId=pms_property.default_pricelist_id.id,
                colorOptionConfig=pms_property.color_option_config,
                preReservationColor=pms_property.pre_reservation_color,
                confirmedReservationColor=pms_property.confirmed_reservation_color,
                paidReservationColor=pms_property.paid_reservation_color,
                onBoardReservationColor=pms_property.on_board_reservation_color,
                paidCheckinReservationColor=pms_property.paid_checkin_reservation_color,
                outReservationColor=pms_property.out_reservation_color,
                staffReservationColor=pms_property.staff_reservation_color,
                toAssignReservationColor=pms_property.to_assign_reservation_color,
                pendingPaymentReservationColor=pms_property.pending_payment_reservation_color,
                warningToInvoiceColor=pms_property.warning_to_invoice_color,
                language=pms_property.lang,
                street=pms_property.street if pms_property.street else None,
                street2=pms_property.street2 if pms_property.street2 else None,
                zip=pms_property.zip if pms_property.zip else None,
                city=pms_property.city if pms_property.city else None,
                stateName=state_name if state_name else None,
                ineCategory=pms_property._get_api_ine_category() or None,
                cardexWarning=pms_property.cardex_warning
                if pms_property.cardex_warning
                else None,
                companyPrivacyPolicy=privacy_policy
                if pms_property.company_id.privacy_policy
                else None,
                isUsedOCR=True if pms_property.ocr_checkin_supplier else False,
                canDownloadIneReport=pms_property._can_download_api_ine_report(),
                maxAmountSimplifiedInvoice=pms_property.max_amount_simplified_invoice
                if pms_property.max_amount_simplified_invoice
                else None,
                supportUrl=RoomdooAppMenu(
                    label=property_support_menu.name,
                    id=property_support_menu.id,
                ),
                linksRoomdoo=[
                    RoomdooAppMenu(
                        label=menu.name,
                        id=menu.id,
                    )
                    for menu in property_menus
                ],
                currency=PmsPropertyCurrency(
                    id=pms_property.company_id.currency_id.id,
                    name=pms_property.company_id.currency_id.full_name,
                    code=pms_property.company_id.currency_id.name,
                ),
            )

        return res

    @api.private
    def get_users(self, pms_property_id):
        result_users = []
        ResUsersInfo = PmsResUsersInfo
        users = (
            self.env["res.users"]
            .sudo()
            .search([("pms_property_ids", "in", pms_property_id)])
        )
        for user in users:
            result_users.append(
                ResUsersInfo(
                    id=user.id,
                    name=user.name,
                    # TODO: Disabled by performance issues
                    #  userImageBase64=user.partner_id.image_1024 or None,
                    userImageBase64=None,
                )
            )
        return result_users
