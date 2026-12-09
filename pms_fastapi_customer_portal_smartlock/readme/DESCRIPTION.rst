Door access codes of the smart locks (``pms_smartlock_base``) in the customer
portal API (``pms_fastapi_customer_portal``). It is installed on its own when
both modules are.

Routes, with the token handling of the other ``/portal/{token}`` routes:

* ``GET /portal/{token}/access-codes``: the door codes of the folio rooms,
  never with their PIN.
* ``POST /portal/{token}/access-codes/reveal``: the PIN of the active codes,
  with the key that confirms it on the keypad (``confirmKey``, empty when the
  vendor has none).

A reservation lists its codes once one of its guests completed the check-in
(pending arrival, on board or out), until it is cancelled or done; the other
rooms of the folio stay hidden. Each live code of the reservation, one per
room after a room change, is ``active`` while it is valid and ``scheduled``
before (``activatesAt``). Without a live code, the most recent one, failed,
cancelled or expired, makes the room ``unavailable``. A room with a smart lock
whose code is not created yet is ``scheduled`` until the arrival. A hotel
without smart locks answers ``{"items": []}``. Date-times are in UTC (``Z``).

Every PIN the reveal returns is logged in the PIN access log of the code
(*Lock Code PIN Access Log*) as an access of the customer portal API user.
