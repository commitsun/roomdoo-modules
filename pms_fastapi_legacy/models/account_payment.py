from odoo import fields, models


class AccountPayment(models.Model):
    _inherit = "account.payment"

    pms_api_counterpart_payment_id = fields.Many2one(
        comodel_name="account.payment",
        string="Int. Transfer Counterpart",
        help="Payment counterpart for internal transfer",
    )
