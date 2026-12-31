Bridge between the PMS and ``l10n_pt_account_invoicexpress``: PMS invoices of a
Portuguese company are certified by InvoiceXpress without the surprises of the
plain connector.

**Invoice or invoice-receipt, decided after the folio is reconciled.** The
document is created once ``pms_autoreconcile_folio_payments`` has matched the
folio payments with the invoice. If the invoice is paid by then, journals with
**Invoice-receipt if paid** issue an invoice-receipt (FR); otherwise an invoice
(FT). Simplified invoice journals issue simplified invoices (FS) and refunds are
credit notes (NC) tied to their invoice.

**Net unit prices.** InvoiceXpress adds the tax of each item on top of its unit
price, so prices that include VAT are sent without it, with four decimals. If
the total InvoiceXpress would compute differs from the invoice total, even by a
cent, the invoice is not validated and nothing is sent. The total InvoiceXpress
returns is checked again before the document is finalized, and so are its base
and taxes when InvoiceXpress gives them: with the same total, they differ when
InvoiceXpress rounds the taxes another way than the company, and the VAT it
declares would not be the VAT in the accounting.

**Lines InvoiceXpress does not accept are refused before calling it**: negative
prices or quantities, and discounts outside 0-100 %.

**No duplicated legal documents.** Every attempt to create a document is
registered in its own transaction before it is sent, and so is every document
created or finalized: the registry survives a rollback of the validation. The
unique id sent (``proprietary_uid``) is built from the database, the invoice
and, from the second attempt on, the number of the attempt, instead of being
random. An attempt whose answer was lost may have left a draft in
InvoiceXpress, which is not a legal document: the next attempt is not refused
for reusing its id. Only one attempt per invoice can be under way: validating
the same invoice twice at the same time (a double click) is refused before
calling InvoiceXpress, and an attempt that died on the way is given up after
two minutes. When a validation fails half way (timeout, lost answer, error
after certifying) and is tried again, the registered document is finalized or
linked to the invoice; another one is never issued for the same content. This
holds even for invoices created and validated in one request, which get a new
id on the retry. The content compared is everything the document says: lines,
dates, reference, notes and the customer data (name, tax id and address), so a
document certified before the customer was corrected is never linked to the
corrected invoice. When the answer to the certification is lost, the message
says so and asks to try again without changing the invoice. If the payment
changed in between, the certified type stays (an invoice-receipt never becomes
an invoice): the chatter of the invoice and the registry say so, for accounting
to apply the payment again or to correct the document with a credit note.

**Documents left without invoice.** When the validation fails after the
certification (a later step of the same request, such as another invoice of
the folio), the document is legal in InvoiceXpress while its invoice is rolled
back or stays in draft. Validated again the same day, the invoice gets that
document. Another day, a document with the same customer and lines is not
issued again: the validation stops with a message that says how to link the
document (with its date, or from the invoice still in draft) or to have it
cancelled in InvoiceXpress first. Every hour, the accounting managers get an
activity for each document that no invoice holds 15 minutes after it was
created; it is closed once the document is linked or discarded.

**The PDF of a certified invoice is the one from InvoiceXpress.** Downloading,
printing several invoices, sending by email or opening the portal gives the
document InvoiceXpress certified (its number, ATCUD and QR code), never Odoo's
own PDF. It is downloaded the first time it is needed and kept in the
attachments of the invoice. When several invoices are printed together, each
one keeps its place. If InvoiceXpress cannot give the PDF, the print stops with
a message. InvoiceXpress allows 100 requests per minute: a print downloads 20
PDFs at most, and when it stops before having them all (that limit or an
error), the PDFs downloaded until then are kept and the message says to print
again.

**Other safeguards:**

* The paid state is never pushed to InvoiceXpress: an invoice-receipt is
  settled when issued and asking again failed after the document was certified.
* The InvoiceXpress credentials are visible to administrators only, and no
  other user can search, group or sort companies by them (which would give
  the key away): they stay in the columns of ``l10n_pt_account_invoicexpress``
  but are no longer stored fields. Any user allowed to validate an invoice can
  still certify it.
* Timeouts, connection errors, error pages and the request limit end in a clear
  message instead of a server error, and the API key never appears in them.
* A document InvoiceXpress refuses to finalize (dated before the last document
  of its series, for instance) is deleted there and discarded at once: nothing
  was certified, and the message says what InvoiceXpress answered.
* A certified invoice cannot be reset to draft: it is corrected with a credit
  note.
* The method that certifies an invoice by itself (its button is hidden) never
  certifies a draft, and only administrators can use it, on invoices validated
  without InvoiceXpress, through the same flow as the validation.
* Every invoice keeps the InvoiceXpress account that certified it. Once the
  company uses another account (from the test account to the real one, for
  instance), the document is never asked to the new account: its PDF, email or
  credit notes, and the retries of an invoice whose document was created in the
  old account, stop with a message.
* Invoices validated together (several invoices or credit notes at once) hold
  a temporary name of their own until InvoiceXpress numbers them, so a series
  that is ahead of the journal (two journals sharing the credit note series)
  does not stop the batch.
* An InvoiceXpress email that fails does not undo the certification.

Without InvoiceXpress credentials on the company the module changes nothing.
