{
    "name": "PMS FastAPI Customer Portal",
    "summary": "Token-authenticated API for the Roomdoo customer portal",
    "version": "16.0.1.0.0",
    "development_status": "Alpha",
    "author": "Commit [Sun]",
    "website": "https://github.com/commitsun/roomdoo-modules",
    "category": "Generic Modules/Property Management System",
    "license": "AGPL-3",
    "depends": [
        "pms_fastapi",
        "pms_partner_identification",
    ],
    "data": [
        "security/ir.model.access.csv",
        "data/res_users.xml",
    ],
    "installable": True,
}
