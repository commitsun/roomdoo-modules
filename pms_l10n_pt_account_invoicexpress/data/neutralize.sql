-- disable InvoiceXpress: a copy of the database must never certify documents
UPDATE res_company
   SET invoicexpress_api_key = NULL,
       invoicexpress_account_name = NULL;
