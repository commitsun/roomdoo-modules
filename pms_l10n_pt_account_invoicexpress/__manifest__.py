{
    "name": "PMS Portugal InvoiceXpress",
    "summary": "Certify PMS invoices with InvoiceXpress safely: net unit prices, "
    "invoice-receipt when the folio is paid, no duplicated documents on retries.",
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
        "security/ir.model.access.csv",
        "security/account_invoicexpress_document_security.xml",
        "data/ir_cron.xml",
        "views/account_journal_views.xml",
        "views/account_move_views.xml",
        "views/account_invoicexpress_document_views.xml",
    ],
    "installable": True,
    "auto_install": True,
}
