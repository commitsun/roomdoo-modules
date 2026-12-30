from odoo import api, fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    # Whoever reads the API key can issue legal documents on behalf of the
    # company: only administrators see the credentials. The bridge reads them
    # as superuser where it needs them, so any user allowed to post an invoice
    # can still certify it.
    invoicexpress_account_name = fields.Char(groups="base.group_system")
    invoicexpress_api_key = fields.Char(groups="base.group_system")

    @api.depends("country_code", "invoicexpress_account_name", "invoicexpress_api_key")
    def _compute_has_invoicexpress(self):
        for company in self:
            company_sudo = company.sudo()
            company.has_invoicexpress = bool(
                company.country_code == "PT"
                and company_sudo.invoicexpress_account_name
                and company_sudo.invoicexpress_api_key
            )
