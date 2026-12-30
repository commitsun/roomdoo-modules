Invoices are validated as usual, from the folio or from the invoice. The
InvoiceXpress number replaces the Odoo number (``FT``, ``FR``, ``FS`` or
``NC`` followed by the number of the series) and the link to the document is
in the **InvoiceXpress** tab.

The PDF of a certified invoice comes from InvoiceXpress. The first print
downloads it, which can take a few seconds while InvoiceXpress prepares it, and
keeps it in the attachments of the invoice.

When the validation fails, the invoice stays in draft and the message says what
to do. Trying again resumes the document already registered, if any.

**Accounting > Configuration > InvoiceXpress documents** lists every document
created in InvoiceXpress. Red lines are documents whose invoice no longer
exists; amber ones, documents whose invoice has not been validated yet. Both
need a look in InvoiceXpress.
