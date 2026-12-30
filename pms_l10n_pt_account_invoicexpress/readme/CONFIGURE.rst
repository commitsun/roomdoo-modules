#. In **Settings > General Settings**, section **InvoiceXpress**, set the
   account name and the API key of the company (administrators only). They are
   the last thing to set: until both are filled in nothing is sent to
   InvoiceXpress, and emptying the key turns it off again. Do not certify real
   invoices with a test account: they keep that account, and their documents
   can never be handled in the real one. Test in journals of their own.
#. In each sales journal, set the **InvoiceXpress document type**: *Invoice*
   for normal invoices, *Simplified Invoice* for simplified ones and *No
   InvoiceXpress document* for journals that must not be certified. On invoice
   journals, tick **Invoice-receipt if paid** to issue invoice-receipts for
   invoices already paid at validation; leave it unticked to issue invoices for
   everything.
#. In InvoiceXpress, have a default series for each document type (invoice,
   invoice-receipt, simplified invoice and credit note).
#. In the same section, leave the **InvoiceXpress Invoice Email Template**
   empty unless InvoiceXpress must email the documents to the customers.

The taxes have to be rounded as InvoiceXpress rounds them (**Settings >
Invoicing > Rounding Method**, line by line by default): a document whose base
or taxes differ from the invoice is not finalized.

The number of decimals of the unit prices sent to InvoiceXpress is the system
parameter ``pms_l10n_pt_account_invoicexpress.unit_price_digits`` (4 by
default).

The scheduled action **InvoiceXpress: alert on documents without invoice** runs
every hour. Its activities go to the accounting managers of the company or,
if there are none, to its administrators.

The number of PDFs downloaded from InvoiceXpress by one print is the system
parameter ``pms_l10n_pt_account_invoicexpress.pdf_downloads_per_request`` (20
by default).

Copies of the database: neutralizing a copy (``odoo-bin neutralize``) empties
the InvoiceXpress account and key of every company. A copy that keeps them
certifies real documents. The unique id sent with each document starts with
the ``database.uuid`` system parameter, which a copy keeps: give a new one to
any copy that calls InvoiceXpress (a test account, for instance), or its
documents may take the unique ids of the original database.
