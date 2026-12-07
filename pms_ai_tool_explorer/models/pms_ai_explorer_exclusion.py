from odoo import fields, models


class PmsAiExplorerExclusion(models.Model):
    """A table or a column that the SQL of the explorer cannot read.

    Rebuilt at every synchronisation of the permissions of the database user
    of the explorer, for the administrators to review what is hidden.
    """

    _name = "pms.ai.explorer.exclusion"
    _description = "Table or column hidden from the AI explorer"
    _order = "relation, column"
    _rec_name = "relation"

    relation = fields.Char(string="Table", required=True, readonly=True, index=True)
    column = fields.Char(readonly=True, help="Empty when the whole table is hidden.")
    reason = fields.Selection(
        [
            ("table", "Table with secrets"),
            ("pattern", "Name of a secret"),
            ("listed", "Identity document or bank account"),
            ("parameter", "Added by a system parameter"),
        ],
        required=True,
        readonly=True,
    )

    def action_explorer_sync(self):
        """Server action of the list: synchronise the permissions now."""
        return self.env["pms.ai.explorer.grants"].action_explorer_sync()
