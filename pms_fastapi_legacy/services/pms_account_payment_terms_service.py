from odoo import api, models

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv

from ..pms_api_rest_utils import pms_api_check_access
from ..router import legacy_route
from ..schemas.pms_account_payment_term import PmsAccountTransactiontTermInfo

SERVICE = "pms.account.payment.term.service"


@legacy_route(
    "GET", ["/payment-terms/"], response_model=list[PmsAccountTransactiontTermInfo]
)
async def get_account_payment_terms(env: AuthenticatedEnv):
    return env[SERVICE].get_account_payment_terms()


class PmsAccountPaymentTermService(models.AbstractModel):
    _name = "pms.account.payment.term.service"
    _description = "Legacy PMS API service: payment-terms"

    @api.private
    def get_account_payment_terms(self):
        PmsAccountPaymenttermInfo = PmsAccountTransactiontTermInfo
        res = []
        payment_terms = self.env["account.payment.term"].sudo().search([])
        pms_api_check_access(user=self.env.user, records=payment_terms)
        for payment_term in payment_terms:
            res.append(
                PmsAccountPaymenttermInfo(
                    id=payment_term.id,
                    name=payment_term.name,
                )
            )
        return res
