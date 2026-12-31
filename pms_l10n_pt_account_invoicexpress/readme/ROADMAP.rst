* The paid state is not sent to InvoiceXpress. Companies under cash accounting
  (*IVA de caixa*) need receipts for the invoices paid afterwards.
* Lines with a negative price, such as commissions or down payments deducted
  from the final invoice, cannot be certified.
* A request refused because of the request limit (HTTP 429) is not retried by
  itself, and the ``Retry-After`` header is not read.
* The PDF of InvoiceXpress is downloaded when the invoice is printed. Downloading
  it in the background right after the certification (``queue_job``) would make
  bulk prints immediate.
* Reprints give the original PDF of InvoiceXpress again: they are not
  marked as copies (second copy).
* Only one tax per line is sent to InvoiceXpress; invoices in a foreign
  currency are checked against the total converted to the company currency.
* Replacing an edited invoice through the APIs of the PMS (``pms_api_rest``,
  ``pms_fastapi``) issues the credit note before the replacement is checked:
  a replacement that cannot be certified leaves the credit note certified.
  Those flows should run the checks of this module on the replacement first.
* The generic parts (net unit price, unique id per attempt, no paid state,
  errors) belong to ``l10n_pt_account_invoicexpress``.
