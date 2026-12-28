Spanish data in the legacy PMS API (`pms_fastapi_legacy`).

`pms_fastapi_legacy` does not depend on the Spanish localization: it reports
and accepts the data of the Spanish guest registration and tax documents
through hooks that do nothing on their own. This module fills them when
the Spanish localization (`pms_l10n_es`, which brings `l10n_es_aeat`) is
installed, and it is installed automatically with it:

- AEAT identification of the contacts without a Spanish tax number:
  reported as their fiscal document, searched when looking up a tax or
  document number, stored when a contact is saved with a document other
  than a tax number, and protected on the system contact of simplified
  invoices.
- Support number of identity documents.
- Relationship of minors with their responsible adult, the unaccompanied
  minors declaration and its guardian authorization (upload, download
  and removal).
- INE category of the property, and the INE and traveller reports.
