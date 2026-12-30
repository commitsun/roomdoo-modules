{
    "name": "PMS Portugal InvoiceXpress",
    "summary": "Certify PMS invoices with InvoiceXpress safely: net unit prices, "
    "invoice-receipt when the folio is paid, clear errors.",
    "version": "16.0.1.0.0",
    "category": "Generic Modules/Property Management System",
    "author": "Commit [Sun]",
    "website": "https://github.com/commitsun/roomdoo-modules",
    "license": "AGPL-3",
    "depends": [
        "l10n_pt_account_invoicexpress",
        "pms_autoreconcile_folio_payments",
    ],
    "data": [
        "views/account_journal_views.xml",
    ],
    "installable": True,
    "auto_install": True,
}
