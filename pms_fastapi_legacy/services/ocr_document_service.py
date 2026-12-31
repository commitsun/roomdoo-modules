from datetime import datetime
from typing import Annotated

from fastapi import Depends

from odoo import _, api, models
from odoo.exceptions import AccessError, MissingError

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv, PublicEnv
from odoo.addons.portal.controllers.portal import CustomerPortal

from ..dependencies import legacy_input
from ..pms_api_rest_utils import pms_api_check_access
from ..router import legacy_route
from ..schemas.pms_ocr import PmsOcrCheckinResult, PmsOcrInput

SERVICE = "ocr.document.service"


@legacy_route("POST", ["/ocr-document/"], response_model=PmsOcrCheckinResult)
async def process_ocr_document(
    env: AuthenticatedEnv,
    input_param: Annotated[PmsOcrInput, Depends(legacy_input(PmsOcrInput))],
):
    return env[SERVICE].process_ocr_document(input_param)


@legacy_route(
    "POST",
    ["/ocr-document/{reservation_id:int}/precheckin-reservation/{token}"],
    response_model=PmsOcrCheckinResult,
)
async def process_ocr_document_public(
    env: PublicEnv,
    reservation_id: int,
    token: str,
    input_param: Annotated[PmsOcrInput, Depends(legacy_input(PmsOcrInput))],
):
    return env[SERVICE].process_ocr_document_public(reservation_id, token, input_param)


class PmsOcr(models.AbstractModel):
    _name = "ocr.document.service"
    _description = "Legacy PMS API service: ocr-document"

    @api.private
    def process_ocr_document(self, input_param):
        pms_property = self.env["pms.property"].sudo().browse(input_param.pmsPropertyId)
        pms_api_check_access(
            user=self.env.user,
            records=pms_property,
        )
        ocr_find_method_name = f"_{pms_property.ocr_checkin_supplier}_document_process"
        if hasattr(pms_property, ocr_find_method_name):
            checkin_data_dict = getattr(pms_property, ocr_find_method_name)(
                input_param.imageBase64Front, input_param.imageBase64Back
            )

        return PmsOcrCheckinResult(
            nationality=checkin_data_dict.get("nationality") or None,
            countryId=checkin_data_dict.get("country_id") or None,
            firstname=checkin_data_dict.get("firstname") or None,
            lastname=checkin_data_dict.get("lastname") or None,
            lastname2=checkin_data_dict.get("lastname2") or None,
            gender=checkin_data_dict.get("gender") or None,
            birthdate=datetime.strftime(
                checkin_data_dict.get("birthdate"), "%Y-%m-%dT%H:%M:%S"
            )
            if checkin_data_dict.get("birthdate")
            else None,
            documentType=checkin_data_dict.get("document_type") or None,
            # documentExpeditionDate=datetime.strftime(
            #     checkin_data_dict.get("document_expedition_date"), "%Y-%m-%dT%H:%M:%S"
            # )
            # if checkin_data_dict.get("document_expedition_date")
            # else None,
            documentSupportNumber=checkin_data_dict.get("document_support_number")
            or None,
            documentNumber=checkin_data_dict.get("document_number") or None,
            residenceStreet=checkin_data_dict.get("residence_street") or None,
            residenceCity=checkin_data_dict.get("residence_city") or None,
            countryState=checkin_data_dict.get("country_state") or None,
            documentCountryId=checkin_data_dict.get("document_country_id") or None,
            zip=checkin_data_dict.get("zip") or None,
        )

    @api.private
    def process_ocr_document_public(self, reservation_id, token, input_param):
        # check if the reservation exists
        reservation_record = self.env["pms.reservation"].sudo().browse(reservation_id)
        if not reservation_record.exists():
            raise MissingError(_("Reservation not found"))

        # check if the reservation is accessible
        try:
            CustomerPortal._document_check_access(
                self,
                "pms.reservation",
                reservation_record.id,
                access_token=token,
            )
        except AccessError as e:
            raise MissingError(_("Reservation not found")) from e

        pms_property = self.env["pms.property"].sudo().browse(input_param.pmsPropertyId)
        ocr_find_method_name = f"_{pms_property.ocr_checkin_supplier}_document_process"
        if hasattr(pms_property, ocr_find_method_name):
            checkin_data_dict = getattr(pms_property, ocr_find_method_name)(
                input_param.imageBase64Front, input_param.imageBase64Back
            )

        return PmsOcrCheckinResult(
            nationality=checkin_data_dict.get("nationality") or None,
            countryId=checkin_data_dict.get("country_id") or None,
            firstname=checkin_data_dict.get("firstname") or None,
            lastname=checkin_data_dict.get("lastname") or None,
            lastname2=checkin_data_dict.get("lastname2") or None,
            gender=checkin_data_dict.get("gender") or None,
            birthdate=datetime.strftime(
                checkin_data_dict.get("birthdate"), "%Y-%m-%dT%H:%M:%S"
            )
            if checkin_data_dict.get("birthdate")
            else None,
            documentType=checkin_data_dict.get("document_type") or None,
            # documentExpeditionDate=datetime.strftime(
            #     checkin_data_dict.get("document_expedition_date"), "%Y-%m-%dT%H:%M:%S"
            # )
            # if checkin_data_dict.get("document_expedition_date")
            # else None,
            documentSupportNumber=checkin_data_dict.get("document_support_number")
            or None,
            documentNumber=checkin_data_dict.get("document_number") or None,
            residenceStreet=checkin_data_dict.get("residence_street") or None,
            residenceCity=checkin_data_dict.get("residence_city") or None,
            countryState=checkin_data_dict.get("country_state") or None,
            documentCountryId=checkin_data_dict.get("document_country_id") or None,
            zip=checkin_data_dict.get("zip") or None,
        )
