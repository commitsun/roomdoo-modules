from odoo import api, models


class PmsReservationLine(models.Model):
    _inherit = "pms.reservation.line"

    @api.depends("sale_channel_id", "reservation_id.agency_id")
    def _compute_default_invoice_to(self):
        """A night with no invoice contact takes the invoice partner of its
        folio. The agency still takes the nights it sold."""
        res = super()._compute_default_invoice_to()
        for night in self:
            if not night.default_invoice_to:
                night.default_invoice_to = (
                    night.reservation_id.folio_id.invoice_partner_id
                )
        return res

    def _is_invoiced_to_agency(self):
        """Whether the night is invoiced to the agency that sold it, as
        ``_compute_default_invoice_to`` decides."""
        self.ensure_one()
        agency = self.reservation_id.agency_id
        return bool(
            agency
            and agency.invoice_to_agency == "always"
            and agency.sale_channel_id == self.sale_channel_id
        )
