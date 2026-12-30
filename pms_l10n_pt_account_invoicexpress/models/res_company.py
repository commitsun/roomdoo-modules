from psycopg2 import sql

from odoo import api, fields, models, tools

# Columns created by l10n_pt_account_invoicexpress for the credentials. They
# keep the values: only the fields on top of them change (see ResCompany).
CREDENTIAL_COLUMNS = ("invoicexpress_account_name", "invoicexpress_api_key")


class ResCompany(models.Model):
    _inherit = "res.company"

    # Whoever reads the API key can issue legal documents on behalf of the
    # company. The groups of a field are only checked when it is read: a
    # stored field can still be searched, grouped and sorted by any user who
    # reads companies, which gives its value away one character at a time.
    # The credentials are therefore not stored fields: they read and write
    # the columns of l10n_pt_account_invoicexpress directly, like the
    # password of res.users, and only administrators see them. The bridge
    # reads them as superuser where it needs them, so any user allowed to
    # post an invoice can still certify it.
    invoicexpress_account_name = fields.Char(
        compute="_compute_invoicexpress_account_name",
        inverse="_inverse_invoicexpress_account_name",
        store=False,
        groups="base.group_system",
    )
    invoicexpress_api_key = fields.Char(
        compute="_compute_invoicexpress_api_key",
        inverse="_inverse_invoicexpress_api_key",
        store=False,
        groups="base.group_system",
    )

    def init(self):
        # The columns exist since l10n_pt_account_invoicexpress was installed:
        # this only covers a database where they were dropped by hand.
        for column in CREDENTIAL_COLUMNS:
            if not tools.column_exists(self.env.cr, self._table, column):
                tools.create_column(self.env.cr, self._table, column, "varchar")

    def _pms_ix_read_credential(self, column):
        """Values of a credential column by company id."""
        ids = tuple({company._origin.id for company in self if company._origin.id})
        if not ids:
            return {}
        query = sql.SQL("SELECT id, {} FROM res_company WHERE id IN %s").format(
            sql.Identifier(column)
        )
        self.env.cr.execute(query, (ids,))
        return dict(self.env.cr.fetchall())

    def _pms_ix_write_credential(self, column):
        query = sql.SQL("UPDATE res_company SET {} = %s WHERE id = %s").format(
            sql.Identifier(column)
        )
        for company in self.filtered("id"):
            self.env.cr.execute(query, (company[column] or None, company.id))

    def _compute_invoicexpress_account_name(self):
        values = self._pms_ix_read_credential("invoicexpress_account_name")
        for company in self:
            company.invoicexpress_account_name = values.get(company._origin.id)

    def _inverse_invoicexpress_account_name(self):
        self._pms_ix_write_credential("invoicexpress_account_name")

    def _compute_invoicexpress_api_key(self):
        values = self._pms_ix_read_credential("invoicexpress_api_key")
        for company in self:
            company.invoicexpress_api_key = values.get(company._origin.id)

    def _inverse_invoicexpress_api_key(self):
        self._pms_ix_write_credential("invoicexpress_api_key")

    @api.depends("country_code", "invoicexpress_account_name", "invoicexpress_api_key")
    def _compute_has_invoicexpress(self):
        for company in self:
            company_sudo = company.sudo()
            company.has_invoicexpress = bool(
                company.country_code == "PT"
                and company_sudo.invoicexpress_account_name
                and company_sudo.invoicexpress_api_key
            )
