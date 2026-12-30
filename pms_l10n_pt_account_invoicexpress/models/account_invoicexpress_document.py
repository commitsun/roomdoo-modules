import logging
from contextlib import contextmanager

from psycopg2 import errors as pg_errors

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# Entries that a retry resumes: they hold a document of InvoiceXpress.
ACTIVE_STATES = ("draft", "finalized")
# Entries of which an invoice may have only one at a time (unique index).
BUSY_STATES = ("sending",) + ACTIVE_STATES
# Seconds after which an attempt still being sent is given up. A request waits
# 15 seconds at most for InvoiceXpress and registers the answer at once: an
# attempt older than this died on the way (worker stopped).
SENDING_TIMEOUT = 120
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
            ("sending", "Being sent to InvoiceXpress"),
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

    def init(self):
        # One attempt under way or one document per invoice: a second
        # validation of the same invoice at the same time is refused.
        self.env.cr.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS
                   account_invoicexpress_document_one_per_move
                ON account_invoicexpress_document (move_id)
             WHERE state IN %s
            """,
            (BUSY_STATES,),
        )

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
            elif (
                entry.invoicexpress_id
                and move.invoicexpress_id == entry.invoicexpress_id
            ):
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
    def _ix_busy_error(self, move):
        return UserError(
            _(
                "%s is being certified with InvoiceXpress by another request right "
                "now. Wait a couple of minutes and look at the invoice again before "
                "trying again.",
                move.display_name,
            )
        )

    @api.model
    def _ix_check_busy(self, env, move):
        """Refuse a second attempt while one is under way for the invoice.

        An attempt still being sent after SENDING_TIMEOUT died on the way: it
        is given up, and the draft it may have left in InvoiceXpress is no
        legal document.
        """
        env.cr.execute(
            """
            UPDATE account_invoicexpress_document
               SET state = 'discarded', note = %s,
                   write_date = now() at time zone 'UTC'
             WHERE move_id = %s AND state = 'sending'
               AND write_date < now() at time zone 'UTC' - %s * interval '1 second'
            RETURNING id
            """,
            (
                _(
                    "Given up: the attempt never registered the answer of "
                    "InvoiceXpress. A draft with its unique id may have been left "
                    "there: it is not a legal document and can be deleted."
                ),
                move.id,
                SENDING_TIMEOUT,
            ),
        )
        given_up = [row[0] for row in env.cr.fetchall()]
        if given_up:
            _logger.warning(
                "InvoiceXpress attempts %s of invoice %s given up", given_up, move.id
            )
        env.cr.execute(
            """
            SELECT 1 FROM account_invoicexpress_document
             WHERE move_id = %s AND state = 'sending'
            """,
            (move.id,),
        )
        if env.cr.fetchone():
            raise self._ix_busy_error(move)

    @api.model
    def _ix_start(self, move, fingerprint):
        """Register an attempt to create the document, before sending it.

        Returns the entry id and the unique id to send. Every attempt sends a
        unique id of its own (see AccountMove._pms_ix_proprietary_uid): one
        whose answer was lost may have left a draft with its id in
        InvoiceXpress, which may refuse the id from then on.
        """
        with registry_env(self.env) as env:
            self._ix_check_busy(env, move)
            env.cr.execute(
                """
                SELECT count(*) FROM account_invoicexpress_document
                 WHERE move_id = %s
                """,
                (move.id,),
            )
            attempt = env.cr.fetchone()[0] + 1
            unique_id = move._pms_ix_proprietary_uid(attempt)
            vals = {
                "company_id": move.company_id.id,
                "move_id": move.id,
                "move_name": move.name,
                "proprietary_uid": unique_id,
                "fingerprint": fingerprint,
                "doc_type": move.invoicexpress_doc_type,
                "document_date": move.invoice_date,
                "amount_total": abs(move.amount_total_signed),
                "state": "sending",
                "user_login": self.env.user.login,
            }
            try:
                entry = env[self._name].create(vals)
            except pg_errors.UniqueViolation:
                # Another request registered its attempt in the meantime.
                raise self._ix_busy_error(move) from None
            return entry.id, unique_id

    @api.model
    def _ix_created(self, entry_id, ix_id, values):
        """Record the draft created for an attempt, before finalizing it.

        False when it could not be recorded, or when the attempt was given up
        in the meantime: the draft must not be finalized then.
        """
        try:
            ix_total = float(values.get("total"))
        except (TypeError, ValueError):
            ix_total = 0.0
        try:
            with registry_env(self.env) as env:
                env.cr.execute(
                    """
                    SELECT state FROM account_invoicexpress_document
                     WHERE id = %s FOR UPDATE
                    """,
                    (entry_id,),
                )
                row = env.cr.fetchone()
                if not row or row[0] != "sending":
                    _logger.warning(
                        "InvoiceXpress attempt %s was given up before its draft %s "
                        "was recorded",
                        entry_id,
                        ix_id,
                    )
                    return False
                env[self._name].browse(entry_id).write(
                    {
                        "state": "draft",
                        "invoicexpress_id": ix_id,
                        "invoicexpress_permalink": values.get("permalink"),
                        "invoicexpress_total": ix_total,
                    }
                )
        except Exception:
            _logger.exception(
                "Could not record InvoiceXpress draft %s of attempt %s",
                ix_id,
                entry_id,
            )
            return False
        return True

    @api.model
    def _ix_update_safe(self, entry_id, vals):
        """Update an entry; a failure is logged and never stops the flow.

        Only for what a retry can do without: the entry already holds the
        InvoiceXpress id, which is what a retry needs to resume, or it is an
        attempt being sent, given up after SENDING_TIMEOUT anyway.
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
            self._ix_check_busy(env, move)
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
                try:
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
                                "Taken over by invoice id %(new)s: it was created "
                                "for invoice id %(old)s, which no longer exists.",
                                new=move.id,
                                old=candidate.move_id,
                            ),
                            candidate.id,
                            candidate.move_id,
                        ),
                    )
                except pg_errors.UniqueViolation:
                    # An attempt for this invoice started in the meantime.
                    raise self._ix_busy_error(move) from None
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
