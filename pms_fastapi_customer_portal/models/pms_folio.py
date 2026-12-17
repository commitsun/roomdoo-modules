from odoo import Command, fields, models


class PmsFolio(models.Model):
    _inherit = "pms.folio"

    invoice_partner_id = fields.Many2one(
        string="Invoice partner",
        help="Contact the nights and services of the folio are invoiced to, "
        "except those invoiced to the agency. Setting it sets the invoice "
        "contact of every night and service of the folio, and those added "
        "later take it as well. Clearing it changes no night or service.",
        comodel_name="res.partner",
        index=True,
        ondelete="restrict",
        tracking=True,
        copy=False,
    )
    portal_invoice_recipient = fields.Char(
        string="Portal invoice recipient",
        readonly=True,
        copy=False,
        help="Line of the customer portal billing list the guest chose, as "
        "the portal API identifies it.",
    )

    def write(self, vals):
        res = super().write(vals)
        if "invoice_partner_id" in vals:
            self._apply_invoice_partner()
            self._add_invoice_partner_to_billing_addresses()
        return res

    def _apply_invoice_partner(self):
        """Invoice the nights and services of each folio to its invoice
        partner, but those that the PMS invoices to the agency.

        The sale lines of the folio copy the invoice contact of the nights and
        services they come from, so they follow on their own. A sale line
        keeps its contact when its nights lose theirs, so a folio without an
        invoice partner leaves its nights and services as they are.
        """
        for folio in self.filtered("invoice_partner_id"):
            nights = folio.reservation_ids.reservation_line_ids.filtered(
                lambda night: not night._is_invoiced_to_agency()
            )
            services = folio.service_ids.filtered(
                lambda service: not service._is_invoiced_to_agency()
            )
            partner_id = folio.invoice_partner_id.id
            nights.write({"default_invoice_to": partner_id})
            services.write({"default_invoice_to": partner_id})

    def _add_invoice_partner_to_billing_addresses(self):
        """Offer the invoice partner where the PMS offers the billing
        addresses: the staff invoice wizard and the automatic invoicing.

        A contact restricted to other properties cannot be a billing address
        of the folio: writing it fails, so it is left out.
        """
        for folio in self:
            partner = folio.invoice_partner_id
            properties = partner.pms_property_ids
            if not partner or (properties and folio.pms_property_id not in properties):
                continue
            if partner not in folio.partner_invoice_ids:
                folio.partner_invoice_ids = [Command.link(partner.id)]

    def _get_folio_services_sale_lines(self, folio, sequence):
        """Invoice the sale lines of the services of the folio itself, out of
        any reservation, as their services, when the folio has an invoice
        partner.

        The PMS copies the invoice contact of the nights and of the services
        of a reservation to their sale lines, but not that of the services of
        the folio, which would not follow the invoice partner. A service
        without invoice contact takes the invoice partner. A folio without
        invoice partner keeps the PMS behaviour.
        """
        sale_lines, sale_lines_to_remove = super()._get_folio_services_sale_lines(
            folio, sequence
        )
        if folio.invoice_partner_id:
            for command in sale_lines:
                values = command[2]
                if command[0] == Command.CREATE:
                    service = self.env["pms.service"].browse(values["service_id"])
                else:
                    service = self.env["folio.sale.line"].browse(command[1]).service_id
                partner = service.default_invoice_to or folio.invoice_partner_id
                values["default_invoice_to"] = partner.id
        return sale_lines, sale_lines_to_remove
