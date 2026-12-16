# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

{
    "name": "PMS Connector Channex",
    "summary": "Channel PMS connector Channex.io",
    "version": "16.0.1.11.0",
    "license": "AGPL-3",
    "development_status": "Alpha",
    "category": "Connector",
    "author": "Roomdoo",
    "website": "https://github.com/commitsun/roomdoo-modules",
    "depends": [
        "connector_pms",
    ],
    "external_dependencies": {"python": ["requests"]},
    "data": [
        "security/ir.model.access.csv",
        "data/queue_data.xml",
        "data/queue_job_function_data.xml",
        "data/cron_data.xml",
        "data/product_template_data.xml",
        "views/channel_channex_rate_plan_views.xml",
        "views/channel_channex_channel_views.xml",
        "views/channel_channex_booking_revision_views.xml",
        "views/channel_channex_backend_views.xml",
        "views/channel_channex_backend_type_views.xml",
        "views/pms_property_views.xml",
        "views/pms_room_type_views.xml",
        "views/product_pricelist_views.xml",
        "views/product_template_views.xml",
        "views/pms_folio_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "connector_pms_channex/static/src/**/*.js",
            "connector_pms_channex/static/src/**/*.xml",
        ],
    },
}
