from odoo import fields, models


class PmsFolioPortalRecipient(models.Model):
    """A company or person a guest added from the customer portal to invoice
    the folio to.

    It keeps what the guest typed, whose name the portal shows back, apart
    from the contact it is invoiced as: that contact may be an existing one
    whose data the guest must not read.
    """

    _name = "pms.folio.portal.recipient"
    _description = "Invoice recipient of a folio added from the customer portal"
    _order = "id"

    folio_id = fields.Many2one(
        string="Folio",
        comodel_name="pms.folio",
        required=True,
        index=True,
        ondelete="cascade",
    )
    partner_id = fields.Many2one(
        string="Contact",
        help="Contact the folio is invoiced to when the guest chooses this "
        "recipient: the one that had its fiscal document, or a new one.",
        comodel_name="res.partner",
        required=True,
        index=True,
        ondelete="cascade",
    )
    name = fields.Char(required=True)
    fiscal_document_type = fields.Char(required=True)
    fiscal_document_number = fields.Char(required=True)
    street = fields.Char()
    zip = fields.Char()
    city = fields.Char()
    country_id = fields.Many2one(
        string="Country", comodel_name="res.country", ondelete="restrict"
    )
    state_id = fields.Many2one(
        string="State", comodel_name="res.country.state", ondelete="restrict"
    )
