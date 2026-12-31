import logging
from contextlib import contextmanager

from psycopg2 import errors as pg_errors

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools.misc import format_date

_logger = logging.getLogger(__name__)

# Entries that a retry resumes: they hold a document of InvoiceXpress.
ACTIVE_STATES = ("draft", "finalized")
# Entries of which an invoice may have only one at a time (unique index).
BUSY_STATES = ("sending",) + ACTIVE_STATES
# Seconds after which an attempt still being sent is given up. A request waits
# 15 seconds at most for InvoiceXpress and registers the answer at once: an
# attempt older than this died on the way (worker stopped).
SENDING_TIMEOUT = 120
# Minutes after which a certified document that no invoice holds is reported
# to the accounting managers (see _cron_alert_unlinked).
ALERT_DELAY_MINUTES = 15
ENTRY_FIELDS = [
    "move_id",
    "proprietary_uid",
    "fingerprint",
    "doc_type",
    "invoicexpress_id",
    "invoicexpress_number",
    "state",
    "note",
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
        yield api.Environment(
            cr,
            SUPERUSER_ID,
            {
                # Entries only carry the alerts of the accounting managers:
                # no chatter messages nor followers for every write.
                "tracking_disable": True,
                "mail_create_nolog": True,
                "mail_create_nosubscribe": True,
            },
        )


class AccountInvoicexpressDocument(models.Model):
    _name = "account.invoicexpress.document"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _description = "InvoiceXpress document registry"
    _order = "id desc"
    _rec_name = "proprietary_uid"
    # The accounting managers only read the registry: let them follow up the
    # alerts (activities) all the same.
    _mail_post_access = "read"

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
    invoicexpress_account = fields.Char(string="InvoiceXpress account", readonly=True)
    fingerprint = fields.Char(readonly=True, index=True)
    content_fingerprint = fields.Char(
        readonly=True,
        index=True,
        help="Fingerprint of the content without the dates: the same sale "
        "invoiced again another day has the same one.",
    )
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
    alert_sent = fields.Boolean(
        string="Reported",
        readonly=True,
        copy=False,
        help="The accounting managers got an activity because no invoice holds "
        "this document.",
    )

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
    def _ix_start(self, move, fingerprint, content_fingerprint=None):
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
                "invoicexpress_account": move._pms_ix_current_account(),
                "fingerprint": fingerprint,
                "content_fingerprint": content_fingerprint,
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
        account = move._pms_ix_current_account()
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
            if entry and entry.invoicexpress_account not in (False, account):
                raise self._ix_other_account_error(entry, move, account)
            if entry:
                return entry.read(ENTRY_FIELDS)[0]
            # Only entries whose invoice no longer exists (committed state): the
            # same content is frequent (the same product for the same
            # customer), orphans are not.
            env.cr.execute(
                """
                SELECT doc.id
                  FROM account_invoicexpress_document doc
                  LEFT JOIN account_move move ON move.id = doc.move_id
                 WHERE doc.company_id = %s AND doc.fingerprint = %s
                   AND doc.state IN %s AND doc.move_id != %s
                   AND move.id IS NULL
                   AND COALESCE(doc.invoicexpress_account, %s) = %s
                 ORDER BY doc.id
                """,
                (company_id, fingerprint, ACTIVE_STATES, move.id, account, account),
            )
            candidates = entries.browse([row[0] for row in env.cr.fetchall()])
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
    def _ix_other_account_error(self, entry, move, account):
        """The document of the invoice was created in another account.

        Even registered as a draft, it may be certified there (the answer of
        the certification was lost), and the old account cannot be asked any
        more: the invoice is not certified again in the account of the
        company.
        """
        return UserError(
            _(
                "%(invoice)s has a document in the InvoiceXpress account "
                "%(account)s, which may be certified there, and the company now "
                "uses %(current)s. It is not issued again in another account: "
                "contact support.",
                invoice=move.display_name,
                account=entry.invoicexpress_account,
                current=account or "-",
            )
        )

    @api.model
    def _ix_unlinked_twins(self, move, content_fingerprint, doc_types):
        """Documents with the content of the invoice, its dates apart, that
        no invoice holds.

        The validation of their invoice failed once they were created: the
        invoice no longer exists, or it is still not validated. They may be
        certified, even registered as drafts (the answer of the certification
        was lost). Issuing the invoice again another day (another date, so
        another fingerprint) would certify the same sale twice. As dicts, with
        the invoice that still exists, if any, in "other".
        """
        if not content_fingerprint:
            return []
        account = move._pms_ix_current_account()
        with registry_env(self.env) as env:
            env.cr.execute(
                """
                SELECT doc.id, doc.move_id, doc.move_name, doc.doc_type,
                       doc.invoicexpress_id, doc.invoicexpress_number,
                       doc.document_date, doc.state
                  FROM account_invoicexpress_document doc
                  LEFT JOIN account_move move ON move.id = doc.move_id
                 WHERE doc.company_id = %s AND doc.content_fingerprint = %s
                   AND doc.state IN %s AND doc.doc_type IN %s
                   AND doc.move_id != %s
                   AND COALESCE(doc.invoicexpress_account, %s) = %s
                   AND (move.id IS NULL
                        OR move.invoicexpress_id IS DISTINCT FROM
                           doc.invoicexpress_id)
                 ORDER BY doc.id
                """,
                (
                    move.company_id.id,
                    content_fingerprint,
                    ACTIVE_STATES,
                    tuple(doc_types),
                    move.id,
                    account,
                    account,
                ),
            )
            rows = env.cr.dictfetchall()
            committed_moves = env["account.move"]
            twins = []
            for row in rows:
                held = False
                for model in (self.env["account.move"].sudo(), committed_moves):
                    if model.search_count(
                        [("invoicexpress_id", "=", row["invoicexpress_id"])], limit=1
                    ):
                        held = True
                        break
                if held:
                    # Linked in the calling transaction (validated together),
                    # or by another invoice than the registered one.
                    continue
                other = self.env["account.move"].sudo().browse(row["move_id"])
                row["other"] = other.exists()
                twins.append(row)
        return twins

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

    # -------------------------------------------------------------------------
    # Alerts
    # -------------------------------------------------------------------------

    def _ix_alert_users(self):
        """Accounting managers of the company, or its administrators: users
        who can open the document."""
        self.ensure_one()
        for xmlid in ("account.group_account_manager", "base.group_system"):
            users = self.env.ref(xmlid).users.filtered(
                lambda user: not user.share
                and user.id != SUPERUSER_ID
                and self.company_id in user.company_ids
                and self.with_user(user).check_access_rights(
                    "read", raise_exception=False
                )
            )
            if users:
                return users
        return self.env["res.users"]

    def _ix_alert_note(self, orphan):
        self.ensure_one()
        doc_types = dict(self._fields["doc_type"]._description_selection(self.env))
        values = {
            "document": doc_types.get(self.doc_type, self.doc_type or ""),
            "number": self.invoicexpress_number or self.invoicexpress_id,
            "date": format_date(self.env, self.document_date),
            "invoice": self.move_name or self.move_id,
        }
        if orphan:
            return _(
                "InvoiceXpress document %(number)s (%(document)s of %(date)s) was "
                "created for invoice %(invoice)s, which no longer exists in Odoo: "
                "its validation failed afterwards. If the document is certified "
                "in InvoiceXpress, invoice the sale again with the same date, "
                "customer and lines and the new invoice gets it; if the sale is "
                "not to be invoiced, cancel the document in InvoiceXpress. If it "
                "is still a draft there, it is not a legal document and can be "
                "deleted.",
                **values,
            )
        return _(
            "InvoiceXpress document %(number)s (%(document)s of %(date)s) was "
            "created for invoice %(invoice)s, which is not validated in Odoo: "
            "validating that invoice again links the document to it. If the "
            "invoice is not needed, cancel the document in InvoiceXpress, or "
            "delete it if it is still a draft there.",
            **values,
        )

    @api.model
    def _cron_alert_unlinked(self):
        """Activity for the accounting managers on every document that no
        invoice holds after ALERT_DELAY_MINUTES.

        A certified document without its invoice is a sale certified in
        InvoiceXpress that Odoo does not show: nobody would notice it in the
        registry alone. Entries still registered as drafts are reported too:
        the answer of their certification may have been lost. The alerts of
        documents linked or discarded since are closed.
        """
        self.flush_model()
        self.env["account.move"].flush_model(["invoicexpress_id"])
        self.env.cr.execute(
            """
            SELECT doc.id, move.id IS NULL
              FROM account_invoicexpress_document doc
              LEFT JOIN account_move move ON move.id = doc.move_id
             WHERE doc.state IN %s AND doc.alert_sent IS NOT TRUE
               AND doc.write_date
                   < now() at time zone 'UTC' - %s * interval '1 minute'
               AND (move.id IS NULL
                    OR move.invoicexpress_id IS DISTINCT FROM doc.invoicexpress_id)
             ORDER BY doc.id
            """,
            (ACTIVE_STATES, ALERT_DELAY_MINUTES),
        )
        for entry_id, orphan in self.env.cr.fetchall():
            entry = self.browse(entry_id)
            users = entry._ix_alert_users()
            if not users:
                _logger.warning(
                    "Nobody to alert about InvoiceXpress document %s without invoice",
                    entry.invoicexpress_number or entry.invoicexpress_id,
                )
                continue
            summary = _(
                "InvoiceXpress document without invoice: %s",
                entry.invoicexpress_number or entry.invoicexpress_id,
            )
            note = entry._ix_alert_note(orphan)
            for user in users:
                entry.activity_schedule(
                    "mail.mail_activity_data_todo",
                    user_id=user.id,
                    summary=summary,
                    note=note,
                )
            entry.alert_sent = True
        solved = self.search(
            [("alert_sent", "=", True), ("activity_ids", "!=", False)]
        ).filtered(lambda entry: entry.link_state in ("linked", "discarded"))
        if solved:
            solved.activity_ids.action_feedback(
                feedback=_(
                    "Solved: the document is linked to its invoice or discarded."
                )
            )
