* The paid state is not sent to InvoiceXpress. Companies under cash accounting
  (*IVA de caixa*) need receipts for the invoices paid afterwards.
* Lines with a negative price, such as commissions or down payments deducted
  from the final invoice, cannot be certified.
* A request refused because of the request limit (HTTP 429) is not retried by
  itself.
* Only one tax per line is sent to InvoiceXpress; invoices in a foreign
  currency are checked against the total converted to the company currency.
* The generic parts (net unit price, stable unique id, no paid state, errors)
  belong to ``l10n_pt_account_invoicexpress``.
