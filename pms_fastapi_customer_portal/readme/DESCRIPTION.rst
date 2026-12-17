API of the Roomdoo customer portal, the page a guest opens from the link of
their booking.

The link carries the folio access token, and the token is the only credential:
every route reads the folio of that token and nothing else. The API runs as
its own FastAPI app, apart from the staff ``pms_api`` app, with a technical
user that may only run FastAPI endpoints.

Routes:

* ``GET /portal/{token}/folio``: the folio, its customer, the stay and the
  sale lines aggregated for display.
* ``GET /portal/{token}/property``: the property of that folio, with its
  address, location, contact, logo, images and default hours.

A token that matches no folio, or a folio that is still a quotation or has no
reservation, answers ``404`` with an ``application/problem+json`` body of type
``/errors/portal-link-not-found``.

Online check-in
~~~~~~~~~~~~~~~

The check-in routes are the staff check-in routes of ``pms_fastapi``, with
``/portal/{token}`` in place of ``/folios/{folio_id}``: same request and
response bodies and the same problems. They reuse the staff check-in helper,
so the modules that extend it, as a localization does, extend these routes as
well.

* ``GET /portal/{token}/checkin-guests``: the guests grouped by room.
* ``GET /portal/{token}/checkin-context``: the property and folio data the
  check-in wizard needs.
* ``GET /portal/{token}/checkin-partners/{checkin_partner_id}``: the stored
  data of a guest.
* ``PATCH /portal/{token}/checkin-partners/{checkin_partner_id}``: update a
  guest with merge-patch semantics (``application/merge-patch+json``); answers
  ``204``. A guest that has left or whose state is cancelled answers ``409``
  ``/errors/guest-read-only``.
* ``POST /portal/{token}/checkin-partners/{checkin_partner_id}/document-scan``:
  read an identity document with the document scanning service of the
  property; nothing is saved on the guest.
* ``GET /portal/{token}/countries``, ``GET /portal/{token}/country-states``
  and ``GET /portal/{token}/id-number-categories``: the catalogs the guest
  data refers to by id, with the query parameters and items of the staff
  ``/countries``, ``/country-states`` and ``/id-number-categories`` routes.

Only a confirmed folio can be checked in: a folio that is done or cancelled
answers as an unknown token. A guest that is not in a live reservation of the
folio answers ``404`` with a problem of type ``/errors/guest-not-found``.

Unlike the reception check-in, a guest written from the portal is never linked
to an existing contact found by its document number: a link holder could
otherwise type someone else's document and read that contact's data back.
When the document belongs to an existing contact, the guest keeps the data
sent but is left without a contact, for the reception to link it; otherwise
it gets a new contact as usual.

Nor does the answer tell whether a document number belongs to someone. A
guest that already has a contact copies its document to it only when no other
contact holds the number (``%`` and ``_`` match any characters in that check);
otherwise the guest keeps the document sent, its contact keeps the one it had,
and the update answers ``204`` as it does for any other number. The reception
check-in still rejects such a number.

Each guest may ask for 5 document scans from the portal. Every scan of a
guest that can be modified counts, whether the document is read or not, and
the count is kept on the guest (*Portal document scans*). Once it is reached,
the scan answers ``429`` with a problem of type
``/errors/document-scan-limit`` and the service is not called. The
``ocrAvailable`` flag of the check-in context still tells whether the
property scans documents at all.

Browsers on another origin may send ``GET``, ``PATCH`` and ``POST`` requests,
with any header.

Invoice partner of the folio
~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The module adds to the folio the contact it is invoiced to (*Invoice
partner*).

The PMS invoices each night and service of a folio to its own invoice contact
(*Invoice to*), and those without one to the generic contact. Setting the
invoice partner of a folio sets the invoice contact of all its nights and
services, and the nights and services added to the folio later take it as
well. The folio sale lines copy the invoice contact of their nights and
services, so staff invoicing and the automatic invoicing follow it. The PMS
does not copy it to the sale lines of the services of the folio itself, out
of any reservation: on a folio with an invoice partner they take it from
their service, or else the invoice partner.

The nights and services that the PMS invoices to the agency, because the
agency invoices them (*Invoice to agency: always*) and sold them through its
sale channel, keep the agency.

Clearing the invoice partner changes no night or service: a sale line keeps
its invoice contact when its nights lose theirs, so they are left as they are.

Changes of the invoice partner are tracked in the folio chatter.

The invoice partner is also added to the billing addresses of the folio, which
the staff invoice wizard and the automatic invoicing offer, unless it is a
contact restricted to other properties. No billing address is removed.

Billing data
~~~~~~~~~~~~

The guest chooses who the folio invoice goes to: a person of the booking, or a
company or person added from the portal.

* ``GET /portal/{token}/billing``: whether the guest may choose
  (``available``), whether the choice can still be changed (``lock``), who can
  be chosen (``recipients``) and the one saved (``recipientId``).
* ``GET /portal/{token}/fiscal-document-types``: the fiscal document types an
  added company or person may be identified with, the items of the staff
  ``/contact-fiscal-document``, which localizations extend.

The billing routes serve the folios whose check-in is served: the billing
form takes its countries and states from the check-in catalogs.

A folio invoiced to its agency (*Invoice Agency*) is not the guest's to
invoice: it is not ``available`` and lists no one. The choice can no longer be
changed once a guest has checked out (``lock`` ``checkedOut``) or a line other
than a down payment has been invoiced (``invoiced``).

``recipients`` holds the holder of the folio, its guests with a name, the
clients of its reservations and the companies and people added, in that order.
Cancelled reservations, agencies and the contact a reservation keeps from a
replaced holder are left out. Each one tells its ``id``, its ``name`` and
whether it is ``selectable``, and no document, as anyone with the link reads
the list. A contact or a name is listed once.

A person is ``selectable`` when its contact has a fiscal number, or an
identity document whose category stands for the VAT (*Partner Field to map*),
or when it has given such a document, with its number and country, in its
check-in, now or before. The last one counts by itself because the portal leaves a guest without contact when its document
belongs to another one: the list must not tell whether a document exists.

A company or person added is listed with the name typed, never with the one of
its contact, which may be an existing one.
