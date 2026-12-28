from typing import Annotated

from fastapi import Depends

from odoo import api, models

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv

from ..dependencies import legacy_input
from ..pms_api_rest_utils import pms_api_check_access
from ..router import legacy_route
from ..schemas.pms_account_journal import (
    PmsAccountJournalInfo,
    PmsAccountJournalSearchParam,
)

SERVICE = "pms.account.journal.service"


@legacy_route("GET", ["/account-journals/"], response_model=list[PmsAccountJournalInfo])
async def get_method_payments(
    env: AuthenticatedEnv,
    account_journal_search_param: Annotated[
        PmsAccountJournalSearchParam,
        Depends(legacy_input(PmsAccountJournalSearchParam)),
    ],
):
    return env[SERVICE].get_method_payments(account_journal_search_param)


class PmsAccountJournalService(models.AbstractModel):
    _name = "pms.account.journal.service"
    _description = "Legacy PMS API service: account-journals"

    @api.private
    def get_method_payments(self, account_journal_search_param):
        pms_property = (
            self.env["pms.property"]
            .sudo()
            .search([("id", "=", account_journal_search_param.pmsPropertyId)])
        )
        pms_api_check_access(
            user=self.env.user,
            records=pms_property,
        )
        result_account_journals = []
        if pms_property:
            method_lines = pms_property._get_payment_methods(
                automatic_included=True,
                room_ids=account_journal_search_param.roomIds or False,
            )
            # Group by journal to avoid duplicates
            seen_journals = {}
            for method_line in method_lines:
                journal = method_line.journal_id
                # REVIEW: avoid send to app generic company journals
                if not journal.pms_property_ids:
                    continue
                if journal.id in seen_journals:
                    seen_journals[journal.id] |= method_line.allowed_on_pms
                else:
                    seen_journals[journal.id] = method_line.allowed_on_pms
            for journal_id, allowed in seen_journals.items():
                journal = self.env["account.journal"].sudo().browse(journal_id)
                result_account_journals.append(
                    PmsAccountJournalInfo(
                        id=journal.id,
                        name=journal.name,
                        type=journal.type,
                        allowedPayments=allowed,
                    )
                )

        return result_account_journals
