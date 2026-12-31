# Copyright 2020-21 Jose Luis Algara (Alda Hotels <https://www.aldahotels.es>)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl.html).

{
    "name": "OCR Klippa",
    "version": "19.0.1.0.0",
    "author": "Commit [Sun], Odoo Community Association (OCA)",
    "license": "AGPL-3",
    "application": True,
    "category": "Generic Modules/Property Management System",
    "website": "https://github.com/OCA/pms",
    "depends": [
        "base_iso3166",
        "base_location",
        "pms_fastapi",
        "pms_partner_type_residence",
        "pms_partner_identification",
    ],
    "external_dependencies": {"python": ["thefuzz"]},
    "data": [
        "data/pms_ocr_klippa_data.xml",
        "views/res_partner_id_category_views.xml",
        "views/klippa_log_views.xml",
        "security/ir.model.access.csv",
    ],
    "installable": True,
}
