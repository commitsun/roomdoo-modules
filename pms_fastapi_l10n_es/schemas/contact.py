from pydantic import Field

from odoo.addons.fastapi.context import odoo_env_ctx
from odoo.addons.l10n_es_aeat_partner_identification.models.res_partner import (
    AEAT_TYPES_ID_CATEGORY_MAP,
)
from odoo.addons.pms_fastapi.schemas import contact

# On a multi-database server the extendable classes can be shared by every
# database of the process, so these extensions also run in databases without
# the Spanish modules. There they must change nothing.


class ContactDetailFiscalDocument(contact.ContactDetail, extends=True):
    comercial: str = Field("", alias="comercial")

    @classmethod
    def from_res_partner(cls, partner):
        obj = super().from_res_partner(partner)
        if (
            "aeat_identification_type" in partner._fields
            and partner.aeat_identification_type
        ):
            obj.fiscalIdNumberType = AEAT_TYPES_ID_CATEGORY_MAP[
                partner.aeat_identification_type
            ]
            obj.fiscalIdNumber = partner.aeat_identification
        return obj


class ContactInsertComercialName(contact.ContactInsert, extends=True):
    comercial: str = Field("", alias="comercial")

    def to_res_partner(self, extra_exclude=None) -> dict:
        env = odoo_env_ctx.get(None)
        if env is not None and "comercial" not in env["res.partner"]._fields:
            extra_exclude = set(extra_exclude or ()) | {"comercial"}
        return super().to_res_partner(extra_exclude=extra_exclude)
