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

Contacts shown in full. The endpoints that give the details of one contact,
folio or guest, in either API, count the distinct contacts that each user sees
in full in each clock hour; the listings never count. Past the limit, the log
gets one line per user and hour,
``contact reveal quota exceeded: user=<id> count=<n> limit=<l> two_factor=<bool> mode=<mode>``,
and, when the limit is enforced, the details of any other contact come with the
hints of the listings until the hour is over:

* ``pms_api_rest.contact_reveal_mode`` (default ``log``): ``off`` counts
  nothing; ``log`` counts and warns but hides nothing; ``enforce`` also hides
  past the limit. Any other value works as ``log``.
* ``pms_api_rest.contact_reveal_limit_2fa`` (default ``150``): distinct
  contacts per hour for an account with two-factor authentication.
* ``pms_api_rest.contact_reveal_limit_no_2fa`` (default ``20``): the same for
  an account without it. ``0`` with ``enforce`` hides every detail from those
  accounts until they enable two-factor authentication.

The logins exempt from the hints of the listings, calling from their
addresses, are not counted. Only API requests count: scheduled actions, RPC
and reports do not. A folio or a guest counts as its contact, or as itself
when it has none, and each contact counts once per user and hour. The counts
are kept in ``pms.api.contact.reveal`` for 48 hours; the daily auto-vacuum
removes older ones.

Each contact is counted in a short transaction of its own, apart from the one
of the request, so that the requests of a user never wait for each other. A
count that would wait more than two seconds for a lock, or that the database
fails, is given up: the details are shown in full, nothing is counted and the
log gets one line,
``contact reveal quota not counted: user=<id> contact=<model>,<id> error=<error>``.

Back office RPC of portal users. The ``/web/dataset/*`` routes (``call_kw``,
``call``, ``call_button``, ``search_read``, ``load`` and ``resequence``) call
any method of any model for any logged in user. A portal user may only make
there the calls of the portal pages of Odoo (group checks, API keys and
two-factor authentication in ``/my/security``, saved payment methods). Any
other call of a portal user gets one line in the log,
``Portal RPC <refused|would be refused>: uid=<id> model='<model>' method='<method>' ip=<address>``.
Internal users are never affected:

* ``pms_api_rest.portal_rpc_mode`` (default ``log``): ``off`` checks nothing;
  ``log`` logs the call and serves it; ``enforce`` logs it and refuses it
  (``Access Denied``). Any other value works as ``log``.
* ``pms_api_rest.portal_rpc_allow`` (default empty): more calls to let
  through, as ``model/method`` pairs separated by commas, for a portal page
  that the log shows is missing.

Both are read on every call: changing them needs no restart.
