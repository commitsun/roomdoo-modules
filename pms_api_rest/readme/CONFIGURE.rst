What one request can read from the API, and which contact details it shows, is
set with system parameters (Settings > Technical > System Parameters). A
missing or unreadable parameter takes its default.

Listing bounds, for the legacy API (``/api``) and, where said, for ``/pmsApi``.
``0`` switches a bound off:

* ``pms_api_rest.listing_max_page_size`` (default ``1000``): largest page that
  a listing returns: ``limit`` of the folio, reservation, partner, invoice and
  transaction lists of ``/api``, and ``page_size`` of the contact, customer,
  guest, supplier and agency lists of ``/pmsApi``. A bigger page is an error
  (HTTP 400), never a shorter list.
* ``pms_api_rest.listing_max_days`` (default ``93``): longest date range of
  the folio list of ``/api``.
* ``pms_api_rest.listing_max_unpaged`` (default ``2000``): most records that
  the folio, partner, invoice and transaction lists of ``/api`` return when
  they are asked without pages.
* ``pms_api_rest.listing_max_unpaged_reservations`` (default ``0``, off): the
  same bound for the reservation list, which integrations read without pages.
* ``pms_api_rest.listing_limits_exempt_addresses`` (default empty): addresses
  or networks, separated by commas, that the date range and the unpaged bounds
  do not apply to. The page size still does.

Contact details in listings. The folio lists of ``/api`` and the contact,
customer, guest, supplier and agency lists of ``/pmsApi`` only give a hint of
them: the email keeps its first two characters and its domain
(``ma***@example.org``); a phone, a VAT number and an identity document number
keep their last three digits (``***412``). The full values come with each
folio or contact, one at a time:

* ``pms_api_rest.listing_mask_contact`` (default ``1``): ``0`` switches the
  hints off.
* ``pms_api_rest.listing_mask_contact_exempt`` (default empty): logins,
  separated by commas, that get the full values in listings, for integrations
  that read them from there.
* ``pms_api_rest.listing_mask_contact_exempt_addresses`` (default empty):
  addresses or networks, separated by commas, that those logins must call from
  to be exempt. With none listed, nobody is exempt: a login alone, and so a
  stolen password, is not enough.

A hint is never stored. When a ``/pmsApi`` client sends back the hint of the
stored value, as a form does with what it was given, the stored value stays;
any other hint is refused (HTTP 400). The legacy API drops any hint it gets.
No email is sent to a masked address.
