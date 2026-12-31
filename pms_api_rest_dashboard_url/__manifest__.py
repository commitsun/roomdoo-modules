{
    "name": "Pms api rest dashboard app link",
    "version": "19.0.1.0.0",
    "category": "Other",
    "author": "Commitsun",
    "maintainer": "Commitsun",
    "license": "AGPL-3",
    "depends": [
        "pms_fastapi_legacy",
        "spreadsheet_dasbhoard_pms",
    ],
    "data": ["data/roomdoo_app_menu.xml"],
    "installable": True,
    "auto_install": True,
    "post_init_hook": "post_init_hook",
}
