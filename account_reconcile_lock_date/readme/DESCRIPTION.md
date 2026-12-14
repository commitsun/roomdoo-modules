Odoo checks no lock date when a reconciliation is undone. The standard
guards fire on writing an entry's date or state and on deleting journal
items, and breaking a reconciliation does neither: a payment can be
detached from an invoice of a closed, already declared period without
anything raising. `account.partial.reconcile.unlink()` even moves the
reversal of the cash basis and exchange difference entries it owns to the
first open day.

This module adds that check. It guards
`account.partial.reconcile.unlink()`, the single bottleneck every way of
undoing a reconciliation goes through: the unreconcile button of the
payment widget, `remove_move_reconcile()`, the unreconcile wizard, undoing
a bank statement reconciliation, cancelling an entry (`button_cancel()`),
deleting entries or journal items and `_reverse_moves(cancel=True)`. It
looks at **both** entries a partial matches, which is what no core guard
does: the case this was written for is an invoice in a closed month
matched against a payment in an open one.

Reconciling is never blocked. Only undoing it.

Resetting to draft or cancelling an entry of a closed period is not this
module's business: the core blocks it for every user, administrators and
`sudo()` included, unless a lock date exception is granted.
