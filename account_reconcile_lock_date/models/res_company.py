from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    reconcile_lock_scope = fields.Selection(
        selection=[
            ("disabled", "Do not block"),
            ("downpayment", "Down payment invoices only"),
            ("all", "Every reconciliation"),
        ],
        string="Reconciliation lock scope",
        default="disabled",
        required=True,
        tracking=True,
        help="Which reconciliations cannot be broken once they involve a locked "
        "period. 'Do not block' disables the guard; 'Down payment invoices only' "
        "guards a reconciliation as soon as either matched entry is a down "
        "payment invoice; 'Every reconciliation' guards them all. The date used "
        "is the lock date the company applies to each entry: the global and hard "
        "lock dates, plus the sales or purchase lock date on journals of those "
        "types.",
    )

    def _get_reconcile_lock_date(self, journal):
        """Lock date enforced when breaking a reconciliation of an entry of
        ``journal``.

        The same date the core enforces on that entry -- the global and hard
        lock dates, plus the sales or purchase lock date on journals of those
        types -- but ignoring lock date exceptions. An exception lets someone
        modify the entries of a closed period; it must not also let them break
        its reconciliations. This guard is lifted with the module's own group.

        Returns ``date.min`` when nothing is locked, like the core, so that
        callers can always compare with ``<=``.
        """
        self.ensure_one()
        return self._get_user_fiscal_lock_date(journal, ignore_exceptions=True)
