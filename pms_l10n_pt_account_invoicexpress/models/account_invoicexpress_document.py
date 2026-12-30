import logging
from contextlib import contextmanager

from odoo import SUPERUSER_ID, _, api, fields, models

_logger = logging.getLogger(__name__)

ACTIVE_STATES = ("draft", "finalized")
ENTRY_FIELDS = [
    "move_id",
    "proprietary_uid",
    "fingerprint",
    "doc_type",
    "invoicexpress_id",
    "invoicexpress_number",
    "state",
]


@contextmanager
def registry_env(env):
    """Superuser environment on its own cursor, committed on exit.

    The registry must outlive a rollback of the transaction that talks to
    InvoiceXpress, and must see what other transactions committed: it is
    read and written only through here. Its records hold no foreign key to
    rows that the calling transaction may not have committed yet (invoices,
    users), which would fail from this cursor.
    """
    with env.registry.cursor() as cr:
        cr.execute("SET LOCAL lock_timeout = '10s'")
        yield api.Environment(cr, SUPERUSER_ID, {})


class AccountInvoicexpressDocument(models.Model):
    _name = "account.invoicexpress.document"
    _description = "InvoiceXpress document registry"
    _order = "id desc"
    _rec_name = "proprietary_uid"

    company_id = fields.Many2one(
        comodel_name="res.company", required=True, readonly=True, index=True
    )
    move_id = fields.Integer(
        string="Invoice ID",
        readonly=True,
        index=True,
        help="Database id of the invoice. A plain number on purpose: the "
        "invoice may have been rolled back by the attempt that created the "
        "document.",
    )
    move_name = fields.Char(string="Invoice number in Odoo", readonly=True)
    invoice_id = fields.Many2one(
        comodel_name="account.move", string="Invoice", compute="_compute_link"
    )
    link_state = fields.Selection(
        selection=[
            ("linked", "Linked to its invoice"),
            ("pending", "Invoice not validated yet"),
            ("orphan", "Invoice no longer exists"),
            ("discarded", "Discarded"),
        ],
        string="Link",
        compute="_compute_link",
        search="_search_link_state",
    )
    proprietary_uid = fields.Char(string="Unique ID", required=True, readonly=True)
    fingerprint = fields.Char(readonly=True, index=True)
    doc_type = fields.Selection(
        selection="_selection_doc_type", string="Document type", readonly=True
    )
    invoicexpress_id = fields.Char(string="InvoiceXpress ID", readonly=True, index=True)
    invoicexpress_number = fields.Char(string="InvoiceXpress number", readonly=True)
    invoicexpress_permalink = fields.Char(string="InvoiceXpress link", readonly=True)
    document_date = fields.Date(readonly=True)
    amount_total = fields.Float(string="Invoice total", readonly=True)
    invoicexpress_total = fields.Float(string="InvoiceXpress total", readonly=True)
    state = fields.Selection(
        selection=[
            ("draft", "Draft in InvoiceXpress"),
            ("finalized", "Certified"),
            ("discarded", "Discarded"),
        ],
        string="Status",
        required=True,
        default="draft",
        readonly=True,
    )
    user_login = fields.Char(string="User", readonly=True)
    note = fields.Text(readonly=True)

    @api.model
    def _selection_doc_type(self):
        return self.env["account.move"]._fields["invoicexpress_doc_type"].selection

    def _compute_link(self):
        moves = (
            self.env["account.move"]
            .sudo()
            .browse([move_id for move_id in self.mapped("move_id") if move_id])
            .exists()
        )
        moves_by_id = {move.id: move for move in moves}
        for entry in self:
            move = moves_by_id.get(entry.move_id)
            entry.invoice_id = move.id if move else False
            if entry.state == "discarded":
                entry.link_state = "discarded"
            elif not move:
                entry.link_state = "orphan"
            elif move.invoicexpress_id == entry.invoicexpress_id:
                entry.link_state = "linked"
            else:
                entry.link_state = "pending"

    def _search_link_state(self, operator, value):
        if operator not in ("=", "!=", "in", "not in"):
            return [("id", "=", 0)]
        values = [value] if isinstance(value, str) else list(value or [])
        self.flush_model()
        self.env["account.move"].flush_model(["invoicexpress_id"])
        self.env.cr.execute(
            """
            SELECT doc.id,
                   CASE WHEN doc.state = 'discarded' THEN 'discarded'
                        WHEN move.id IS NULL THEN 'orphan'
                        WHEN move.invoicexpress_id = doc.invoicexpress_id
                            THEN 'linked'
                        ELSE 'pending'
                   END
              FROM account_invoicexpress_document doc
              LEFT JOIN account_move move ON move.id = doc.move_id
            """
        )
        ids = [doc_id for doc_id, link in self.env.cr.fetchall() if link in values]
        return [("id", "in" if operator in ("=", "in") else "not in", ids)]

    # -------------------------------------------------------------------------
    # Access from the posting flow (own transaction)
    # -------------------------------------------------------------------------

    @api.model
    def _ix_register(self, move, payload, fingerprint, ix_id, values):
        """Register a document just created in InvoiceXpress (still a draft)."""
        try:
            ix_total = float(values.get("total"))
        except (TypeError, ValueError):
            ix_total = 0.0
        vals = {
            "company_id": move.company_id.id,
            "move_id": move.id,
            "move_name": move.name,
            "proprietary_uid": payload.get("proprietary_uid") or ix_id,
            "fingerprint": fingerprint,
            "doc_type": move.invoicexpress_doc_type,
            "invoicexpress_id": ix_id,
            "invoicexpress_permalink": values.get("permalink"),
            "document_date": move.invoice_date,
            "amount_total": abs(move.amount_total_signed),
            "invoicexpress_total": ix_total,
            "state": "draft",
            "user_login": self.env.user.login,
        }
        with registry_env(self.env) as env:
            return env[self._name].create(vals).id

    @api.model
    def _ix_update_safe(self, entry_id, vals):
        """Update an entry; a failure is logged and never stops the flow.

        Only used where the entry already holds the InvoiceXpress id, which is
        what a retry needs to resume.
        """
        try:
            with registry_env(self.env) as env:
                env[self._name].browse(entry_id).write(vals)
        except Exception:
            _logger.exception("Could not update InvoiceXpress registry %s", entry_id)
            return False
        return True

    @api.model
    def _ix_get_resumable(self, move, fingerprint):
        """Entry to resume for this invoice, as a dict, or False.

        First the document registered for this very invoice. Otherwise an
        orphan with the same content: the attempt that created it rolled its
        invoice back (an invoice created and validated in one request takes
        a new id on the retry). It is claimed at once so that no other
        invoice takes it.
        """
        company_id = move.company_id.id
        with registry_env(self.env) as env:
            entries = env[self._name]
            entry = entries.search(
                [
                    ("company_id", "=", company_id),
                    ("move_id", "=", move.id),
                    ("state", "in", ACTIVE_STATES),
                ],
                limit=1,
            )
            if entry:
                return entry.read(ENTRY_FIELDS)[0]
            candidates = entries.search(
                [
                    ("company_id", "=", company_id),
                    ("fingerprint", "=", fingerprint),
                    ("state", "in", ACTIVE_STATES),
                    ("move_id", "!=", move.id),
                ],
                order="id",
            )
            for candidate in candidates:
                if not self._ix_is_orphan(candidate, env):
                    continue
                env.cr.execute(
                    """
                    UPDATE account_invoicexpress_document
                       SET move_id = %s, move_name = %s, note = %s,
                           write_date = now() at time zone 'UTC'
                     WHERE id = %s AND move_id = %s
                    """,
                    (
                        move.id,
                        move.name,
                        _(
                            "Taken over by invoice id %(new)s: it was created for "
                            "invoice id %(old)s, which no longer exists.",
                            new=move.id,
                            old=candidate.move_id,
                        ),
                        candidate.id,
                        candidate.move_id,
                    ),
                )
                if env.cr.rowcount:
                    candidate.invalidate_recordset()
                    return candidate.read(ENTRY_FIELDS)[0]
        return False

    @api.model
    def _ix_is_orphan(self, candidate, env):
        """True when no invoice holds the candidate any more.

        Checked in both snapshots: the calling transaction (invoices it
        created) and a fresh one (invoices other transactions committed).
        """
        moves = self.env["account.move"].sudo()
        for model in (moves, env["account.move"]):
            if candidate.move_id and model.browse(candidate.move_id).exists():
                return False
            if model.search_count(
                [("invoicexpress_id", "=", candidate.invoicexpress_id)], limit=1
            ):
                return False
        return True
