Public API of the web booking engine, served as its own FastAPI app under
``/booking-engine/v1``. It needs no token: the engine calls it from the browser
of the hotel website.

``GET /properties/{propertyId}/availability`` returns what the room selection
page shows for a stay: the room types free for every night, the rates
(pricelists) with their cancellation policy, one offer per rate and board, and
the recommended rooms for the guests searched.

* **Availability** counts the rooms free the whole stay, not night by night.
  Each rate applies the restrictions of its availability plan (closed days,
  minimum and maximum stay), and every rate shares the inventory the property
  puts on sale in the sale channel of the engine (quota and maximum
  availability of the inventory rules).
* **Board services** are the ones each pricelist sells for the stay, those its
  availability plan does not close; Room Only is offered when the pricelist
  sells it. A board service is told apart by its internal reference.
* **Prices** are what the reservation would bill, taxes included: the room
  price of each night for the adults of the room, the board service per guest
  and the tourist tax. A night with no price set in the pricelist makes the
  offer unavailable, instead of selling the product list price; a room type
  deriving its price from another one is priced when its base room type is.
* **Cancellation** comes from the cancellation rule of the pricelist: free
  until the end of the deadline day in the property time zone, or non
  refundable when that day has already passed.
* **Content**: the photos of a room type are its images for the property (its
  own ones and the common ones), as public URLs; its size is the smallest one of
  its rooms there.
* **Recommended** is the cheapest way to lodge every guest in the rooms
  searched, with the least spare capacity.

``GET /properties/{propertyId}/calendar`` feeds the date picker, up to three
months at a time: for each night, whether the party can be lodged, the shortest
stay from that night that can lodge it, the cheapest price of that one night
among the offers allowing that stay (as the availability prices a one night
stay) and whether arrival is closed. A minimum stay or a closed arrival does not
take the night out: it is still sold for other stays.

Request errors (invalid search, missing or malformed parameters, unknown
property or route) are RFC 9457 ``application/problem+json`` responses.
Availability and calendar answers are reused for a short while (60 seconds by
default, system parameter ``pms_fastapi_booking_engine.availability_cache_ttl``)
unless the ARI of the stay changes.
