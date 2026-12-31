#. Create a direct, on-line sale channel for the booking engine and add the
   pricelists the engine sells to it. The board services each pricelist sells
   are the offers of each room type; give each one an internal reference.
#. To limit the rooms the engine sells, add inventory rules for its sale
   channel.
#. On each property to sell online, open the *Booking Engine* tab and set
   that sale channel. A property without it answers 404.
#. Upload the photos in the *Images* tab of each room type, for one property or
   for all of them, and set the size of the rooms.
#. Uncheck *Recommend Rooms in the Booking Engine* to hide the recommended
   rooms of a property.

The module creates the *PMS Booking Engine API* endpoint, run by the
*PMS Booking Engine* user. It does not publish its documentation: to read it on
a test database, check *Expose FastAPI docs* on the endpoint and open
``/booking-engine/v1/docs``.

The photos are opened by anonymous browsers as the public user, who reads only
those of its companies: in a database that sells the hotels of several
companies online, add all of them to the public user.

To take bookings:

#. In the *Booking Engine* tab, list in *Booking Engine Allowed Origins* the
   websites that show the engine and that the guest comes back to from the
   payment gateway, one per line, e.g. ``https://www.example.com``. A return
   URL elsewhere is refused, and only the origins of all the properties can
   call the engine from the browser (CORS). They are saved as browsers send
   them, in lowercase, the host in IDNA and without the default port; a path,
   ``*`` or anything else that is not the origin of a website is refused.
#. Set how many minutes the rooms stay held while the guest pays in
   *Booking Engine Hold (minutes)*; 15 by default.
#. Under *Unpaid Bookings*, limit the bookings without payment the property
   takes in a period, 60 minutes by default and a day at most: per email (3),
   per IP address (10) and in all (30), where 0 means no limit. They are the
   holds waiting for their payment and the bookings with nothing paid online
   whose stay has not ended: an expired hold, a paid booking or a cancelled
   stay locks nobody out. An email counts by mailbox (case, ``+tags`` and the
   dots of Gmail do not make another one) and an IPv6 address by its ``/64``
   network. *Unpaid Room-Nights per Guest* limits the room-nights one email or
   one IP address keeps without payment, whenever they were booked: 150 by
   default, which is the largest booking the engine takes (5 rooms for 30
   nights) and the least it accepts, or 0 for no limit. Past a limit, the
   creation answers ``429`` with ``Retry-After``.
#. Publish the payment providers of the property (*Published*, in test or
   enabled state). A gateway takes part through its own bridge module, e.g.
   *PMS FastAPI Booking Engine - Redsys*.

Behind a reverse proxy, run Odoo with ``proxy_mode``: the IP address of the
guest, the one the booking conditions are accepted from and the one the limit
per IP address counts, is then the address the proxy adds to
``X-Forwarded-For``. Odoo takes it only when the proxy sends
``X-Forwarded-Host`` too; otherwise every guest comes from the address of the
proxy. The address the client itself sends in ``X-Forwarded-For`` is never
used. Guests behind one public address, such as the network of a company or
of a mobile carrier, share the limits per IP address: raise them, or set 0,
if they stop real guests.

The calendar prices at most 6000 nights by room types by rates by rooms
searched at once; a longer window answers ``window-too-long`` with the
``maxNights`` of the property for that search. The system parameter
``pms_fastapi_booking_engine.calendar_max_evaluations`` changes that cap.
