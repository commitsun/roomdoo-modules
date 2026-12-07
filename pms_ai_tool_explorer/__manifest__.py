{
    "name": "PMS AI Tool Explorer",
    "summary": "Free SQL reading, schema and code of the database for the AI, "
    "for a trusted team",
    "version": "16.0.1.0.0",
    "category": "Generic Modules/Property Management System",
    "author": "Commit [Sun]",
    "website": "https://github.com/commitsun/roomdoo-modules",
    "license": "AGPL-3",
    "depends": ["pms_ai_tool"],
    "data": [
        "security/security.xml",
        "security/ir.model.access.csv",
        "data/ai_tools.xml",
        "data/ir_cron.xml",
        "views/pms_ai_explorer_views.xml",
    ],
    "post_init_hook": "post_init_hook",
    "installable": True,
    "application": False,
}
