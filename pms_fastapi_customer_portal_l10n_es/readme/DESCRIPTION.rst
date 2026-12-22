Spanish fiscal documents in the billing data of the customer portal
(``pms_fastapi_customer_portal``). Installed on its own when the portal and
the Spanish localization of the staff API (``pms_fastapi_l10n_es``) are.

The fiscal document types are those of the Spanish staff API: the VAT, and the
passport, residential certificate and another document, which are kept in the
AEAT identification of the contact.

Person of the booking:

* The AEAT number of a contact without VAT is its fiscal number, so it can be
  chosen, and it gets no identity document copied to its VAT.
* A DNI or a NIE stands for the VAT. A passport does not.

Company or person:

* A passport with an address in Spain answers the field error
  ``spanishPassport``: a Spaniard is not invoiced with a passport, as the
  staff invoice check rules. The portal does not ask where the passport was
  issued, so the country of the address stands for it.
* The contact that already has an AEAT document is found as the staff
  contacts find its duplicates (``get_duplicate_aeat``), and used as it is.
