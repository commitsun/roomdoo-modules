from odoo.addons.pms_fastapi.schemas import agency


class AgencyIdImageComercial(agency.AgencyIdImage, extends=True):
    @classmethod
    def parse_common_fields(cls, partner) -> dict:
        data = super().parse_common_fields(partner)
        # The trade name field may not exist here: see schemas/contact.py
        comercial = partner.comercial if "comercial" in partner._fields else False
        data["name"] = comercial or partner.name
        return data
