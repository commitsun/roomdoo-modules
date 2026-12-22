from odoo import api, models


class PmsService(models.Model):
    _inherit = "pms.service"

    @api.depends("sale_channel_origin_id", "folio_id.agency_id")
    def _compute_default_invoice_to(self):
        """A service with no invoice contact takes the invoice partner of its
        folio. The agency still takes the services it sold."""
        res = super()._compute_default_invoice_to()
        for service in self:
            if not service.default_invoice_to:
                service.default_invoice_to = service.folio_id.invoice_partner_id
        return res

    def _is_invoiced_to_agency(self):
        """Whether the service is invoiced to the agency that sold it, as
        ``_compute_default_invoice_to`` decides."""
        self.ensure_one()
        agency = self.folio_id.agency_id
        return bool(
            agency
            and agency.invoice_to_agency == "always"
            and agency.sale_channel_id == self.sale_channel_origin_id
        )
