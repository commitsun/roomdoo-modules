Go to **Settings \> Accounting**, section **Invoicing**, and set
**Reconciliation lock date**. The setting is stored per company.

It is a scope selector:

- **Do not block** -- the guard is disabled. This is the default, so
  installing the module changes nothing until somebody opts in.
- **Down payment invoices only** -- a reconciliation is guarded as soon
  as *either* matched entry is a down payment invoice.
- **Every reconciliation** -- all of them are guarded.

The date used for each entry is the one the core enforces on it: the
global and hard lock dates, plus the sales lock date on sales journals and
the purchase lock date on purchase journals. A database migrated from 16.0
gets its monthly close (`period_lock_date`) as the sales and purchase lock
dates, so payments, which are in bank and cash journals, only take the
global lock date.

Lock date exceptions are ignored on purpose: an exception lets its user
modify the entries of a closed period, not break their reconciliations.
That takes the group described below.

## Scope

**Down payment invoices only** delegates to
`account.move._is_downpayment()`. That is a hook of `account` which
returns `False` on its own and is overridden by `sale` (invoices whose
sale order lines are all down payments) and, on a PMS install, by `pms`
(invoices whose folio lines are all down payments). On a database with
neither of them installed this scope behaves exactly like *Do not
block*.

Because the predicate has `all()` semantics, a **mixed final invoice**
that deducts a down payment is *not* itself a down payment invoice and
is therefore out of scope. Override
`account.move._is_reconcile_lock_in_scope()` to change what the guard
considers in scope -- that method is the extension point and it is the
only thing another module needs to touch.

## Bypass

Two escapes, both explicit:

- The group **Accounting / Skip reconciliation lock date**. Grant it to
  the accountant who has to fix something and remove it afterwards. Note
  that `sudo()` does **not** lift the guard -- group membership is
  checked against the acting user -- so scheduled actions running as
  OdooBot are blocked like anybody else. That is deliberate, but it
  means enabling a scope other than *Do not block* will make any
  automated flow that undoes reconciliations of closed periods fail
  loudly.
- The context key `bypass_reconcile_lock_date`, for migration scripts.
  The guard also sets it itself before delegating to `super()`, so the
  core's own reversal of cash basis and exchange difference entries --
  which loops back into `unlink()` -- does not deadlock against it.
