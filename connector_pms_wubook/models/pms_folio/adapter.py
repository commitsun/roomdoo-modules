# Copyright 2021 Eric Antones <eantones@nuobit.com>
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import datetime

from odoo.exceptions import ValidationError

from odoo.addons.component.core import Component
from odoo.addons.connector_pms.components.adapter import ChannelAdapterError

from ...models.pms_reservation.mapper_import import get_room_type


def roomdays_board(room):
    """Board of the room when every night carries the same one.

    Some channels send the board on each night instead of on the room. Nights
    with no board are ignored, and ``nb`` is no board at all.
    """
    codes = {day.get("board_code") for day in room.get("roomdays") or []}
    codes.discard(None)
    if len(codes) != 1:
        return None
    code = codes.pop()
    return code if code != "nb" else None


class ChannelWubookPmsFolioAdapter(Component):
    _name = "channel.wubook.pms.folio"
    _inherit = "channel.wubook.adapter"

    _apply_on = "channel.wubook.pms.folio"

    _id = "reservation_code"

    # CRUD
    # pylint: disable=W8106
    def create(self, values):
        """
        * new_reservation(token, lcode, dfrom, dto, rooms, customer,
               amount[, origin= 'xml', ccard= 0, ancillary= 0, guests= 0,
               ignore_restrs= 0, ignore_avail= 0])
           https://tdocs.wubook.net/wired/rsrvs.html#new_reservation
        """
        raise ChannelAdapterError(
            self.env._("Create reservations is currently not supported")
        )

    def read(self, _id, ancillary=True):
        """
        * fetch_booking(token, lcode, rcode[, ancillary= False])
           https://tdocs.wubook.net/wired/fetch.html#fetch_booking
        """
        kw_params = {
            "rcode": _id,
        }
        if ancillary:
            kw_params["ancillary"] = 1
        params = self._prepare_parameters(kw_params, ["rcode"], ["ancillary"])
        values = self._exec("fetch_booking", *params)
        self._format_folio_data(values)
        self._reorg_folio_data(values)
        if not values:
            return False
        return values[0]

    def search_read(  # noqa: C901
        self, domain, ancillary=True, mark=False, only_codes=False
    ):
        """
        * fetch_new_bookings(token, lcode[, ancillary=0, mark=1])
           https://tdocs.wubook.net/wired/fetch.html#fetch_new_bookings

        * fetch_bookings(token, lcode[, dfrom= None, dto= None, oncreated= 1,
                                        ancillary= 0])
           https://tdocs.wubook.net/wired/fetch.html#fetch_bookings
           If not filter (dfrom and dto) is specified, this call will be equal
           to a fetch_new_bookings() call, with mark parameter = 1.

        * fetch_bookings_codes(token, lcode, dfrom, dto[, oncreated= 1])
           https://tdocs.wubook.net/wired/fetch.html#fetch_bookings_codes

        * fetch_booking(token, lcode, rcode[, ancillary= False])
           https://tdocs.wubook.net/wired/fetch.html#fetch_booking
        """
        # TODO: refactor, split into smaller methods
        kw_params = {}
        date_field = "date_arrival"
        domain_date, domain = self._extract_domain_clauses(domain, date_field)
        if domain_date:
            kw_params["oncreated"] = 0
            if self._extract_domain_clauses(domain, "date_received_time")[0]:
                raise ValidationError(
                    self.env._(
                        "Only allowed 'date_arrival' or 'date_received_time' not both"
                    )
                )
        else:
            date_field = "date_received_time"
            domain_date, domain = self._extract_domain_clauses(domain, date_field)
        if domain_date:
            kw_params = {
                **kw_params,
                **self._domain_to_normalized_dict(domain_date, date_field),
            }
            date_field_args = [f"{date_field}_{x}" for x in ["from", "to"]]
            if only_codes:
                params = self._prepare_parameters(
                    kw_params, date_field_args, ["oncreated"]
                )
                values = self._exec("fetch_bookings_codes", *params)
            else:
                if ancillary:
                    kw_params["ancillary"] = 1
                params = self._prepare_parameters(
                    kw_params, [], date_field_args + ["oncreated", "ancillary"]
                )
                values = self._exec("fetch_bookings", *params)
            if mark:
                reservation_codes = [x[self._id] for x in values]
                self.write(
                    reservation_codes,
                    {
                        "mark": 1,
                    },
                )
        else:
            if ancillary:
                kw_params["ancillary"] = 1
            reservation_codes = None
            if domain:
                domain_code = self._extract_domain_clauses(domain, self._id)[0]
                if domain_code:
                    code_d = self._domain_to_normalized_dict(domain_code)
                    reservation_codes = code_d.get(self._id)
            if reservation_codes:
                if not isinstance(reservation_codes, (tuple, list)):
                    reservation_codes = [reservation_codes]
                values = []
                for rcode in reservation_codes:
                    value = self.read(rcode, ancillary=ancillary)
                    if value:
                        values.append(value)
                if mark:
                    self.write(
                        reservation_codes,
                        {
                            "mark": 1,
                        },
                    )
            else:
                kw_params["mark"] = mark and 1 or 0
                params = self._prepare_parameters(kw_params, [], ["ancillary", "mark"])
                # cycle call, 120 for each call, with mark=1
                # otherwise it goes to infinite loop
                values = []
                while True:
                    value = self._exec("fetch_new_bookings", *params)
                    values += value
                    if not value or not mark:
                        break

        self._format_folio_data(values)
        values = self._filter(values, domain)
        self._reorg_folio_data(values)

        return values

    def search(self, domain):
        values = self.search_read(domain)
        ids = [x[self._id] for x in values]
        return ids

    # pylint: disable=W8106
    def write(self, _ids, values):
        """
        * mark_bookings(token, lcode, reservations)
           https://tdocs.wubook.net/wired/fetch.html#mark_bookings
        * cancel_reservation(token, lcode, rcode[, reason= '', send_voucher= 1])
           https://tdocs.wubook.net/wired/rsrvs.html#cancel_reservation
        * confirm_reservation(token, lcode, rcode[, reason= '', send_voucher= 1])
           https://tdocs.wubook.net/wired/rsrvs.html#confirm_reservation
        * reconfirm_reservation(token, lcode, rcode[, reason= '', send_voucher= 1])
           https://tdocs.wubook.net/wired/rsrvs.html#reconfirm_reservation
        """
        if not isinstance(_ids, (tuple, list)):
            _ids = [_ids]

        # plan values
        if _ids:
            if "mark" in values:
                if values["mark"] == 1:
                    params = self._prepare_parameters(
                        {"reservations": _ids},
                        ["reservations"],
                    )
                    self._exec("mark_bookings", *params)

    def delete(self, _id):
        raise ChannelAdapterError(self.env._("Reservations cannot be deleted"))

    # MISC
    def push_activation(self, url, test=0):
        """
        https://tdocs.wubook.net/wired/fetch.html#push_activation
        """
        params = self._prepare_parameters({"url": url, "test": test}, ["url"], ["test"])
        self._exec("push_activation", *params)

    def push_url(self):
        """
        https://tdocs.wubook.net/wired/fetch.html#push_url
        """
        url = self._exec("push_url")
        return url

    # aux
    def _format_folio_data(self, values):
        # https://tdocs.wubook.net/wired/fetch.html#reservation-representations
        conv_mapper = {
            "/dayprices": lambda x: int(x),
            "/rooms": lambda x: [int(x) for x in x.split(",")],
            "/date_received_time": lambda x: datetime.datetime.strptime(
                x, f"{self._date_format} %H:%M:%S"
            ),
            "/booked_rooms/roomdays/day": lambda x: datetime.datetime.strptime(
                x, self._date_format
            ).date(),
            "/date_departure": lambda x: datetime.datetime.strptime(
                x, self._date_format
            ).date(),
            "/date_arrival": lambda x: datetime.datetime.strptime(
                x, self._date_format
            ).date(),
            "/arrival_hour": lambda x: x != "--" and x or None,
            "/boards": lambda x: int(x),
            # "/roomnight": lambda x: REMOVE_STRING, # deprecated
            # "/date_received": lambda x: REMOVE_STRING,  # deprecated
            # "/deleted_at": lambda x: REMOVE_STRING,  # deprecated
        }
        self._convert_format(values, conv_mapper)

    def _reorg_folio_data(self, values):
        # reorganize data
        for value in values:
            # If the reservation is for a single room, the children
            # field unequivocally gives us the number of children in the room
            # and the men field gives us the number of adults.
            if len(value["booked_rooms"]) == 1:
                occupancies_d_children = {
                    value["booked_rooms"][0]["room_id"]: value["children"]
                }
                occupancies_d = {value["booked_rooms"][0]["room_id"]: value["men"]}
            # TODO: If the reservation is for multiple rooms, the children
            # field don't give us the number of children in the room,
            # and we need a heuristic to determine the number of children per room
            # Only Booking.com send the children field for multiple rooms
            # (view down in the code if id_channel == 2)
            else:
                occupancies_d = {
                    x["id"]: x["occupancy"] for x in value.pop("rooms_occupancies")
                }
                occupancies_d_children = {}
            boards_d = {}
            boards = value.pop("boards")
            if boards:
                boards_d = {k: v != "nb" and v or None for k, v in boards.items()}

            channel_data = value.get("channel_data")
            id_channel = value["id_channel"]
            backend_type = self.backend_record.backend_type_id.child_id
            ota = backend_type.ota_ids.filtered(
                lambda r, id_channel=id_channel: r.wubook_ota == id_channel
            )
            agency = False
            if ota:
                agency = ota.agency_id
            # TODO: Add tax_included field in Agencies with True/False/Automatic options
            vat_included = (
                channel_data.get("vat_included", True) if id_channel != 2 else True
            )
            customer_notes = value.pop("customer_notes")
            # Some channels (e.g. bed banks) identify the booking with a locator
            # of their own besides the reservation code, and expect to find it
            # on the invoice.
            ancillary = value.get("ancillary")
            locator = ancillary.get("Locator") if isinstance(ancillary, dict) else None
            ota_locator = str(locator).strip() if locator else False
            reservations = []

            for room in value.pop("booked_rooms"):
                room_id = room["room_id"]
                # TODO: move the following code to method and
                #  remove boards_d
                board = boards_d.get(room_id)
                # Default per-room occupancy/children from the room_id-keyed
                # dicts. NOTE: when a booking has several rooms of the SAME room
                # type they share room_id, so these dicts collapse to a single
                # entry and can no longer hold per-room guest counts. The
                # Booking.com branch below overrides them with the authoritative
                # per-room ancillary data.
                occupancy = occupancies_d.get(room_id)
                children = occupancies_d_children.get(room_id)
                if id_channel == 2:  # Booking.com
                    # Board services can be included in the rate
                    # plan and detected by the WuBook API
                    detected_board = value.get("ancillary", {}).get("Detected Board")
                    board = detected_board != "nb" and detected_board or None
                    # Booking.com sends the real per-room guest counts in each
                    # booked_room's ancillary. Read them directly instead of the
                    # room_id-keyed dict, which collapses rooms of the same type
                    # (e.g. 2 rooms with 1 and 2 adults would both end up as 1).
                    guests_adults = room.get("ancillary", {}).get("guests_adults")
                    if guests_adults:
                        occupancy = guests_adults
                    guests_children = room.get("ancillary", {}).get("guests_children")
                    if guests_children:
                        children = guests_children
                if not board:
                    # Mirai and other channels send the board of each night
                    board = roomdays_board(room)
                if not occupancy:
                    occupancy = self._get_default_occupancy(room_id)
                if id_channel == 43:  # AirBnb
                    # Add commission in price
                    self.apply_gross_prices_airbnb(
                        room=room,
                        commission=float(
                            value.get("ancillary", {}).get("Commission", 0)
                        ),
                    )
                lines = []
                room_rate_id = None
                for days in room["roomdays"]:
                    if not days["rate_id"] or days["rate_id"] == -1:
                        # TODO: If -1 warning in folio (pricelist unknown)
                        rate_id = self.backend_record.pricelist_external_id
                    else:
                        rate_id = days["rate_id"]
                    if room_rate_id is None:
                        room_rate_id = rate_id
                    else:
                        if room_rate_id != rate_id:
                            raise ValidationError(
                                self.env._(
                                    "Found different pricelists on the same reservation"
                                )
                            )
                    lines.append(
                        {
                            "ancillary": days.get("ancillary"),
                            "price": days["price"],
                            "day": days["day"],
                            "room_id": room_id,
                            "board": board,
                            "occupancy": occupancy or 1,
                            "children": children or 0,
                            "board_included": id_channel != 0,
                            "vat_included": vat_included,
                            "agency_id": agency.id if agency else False,
                            "rate_id": room_rate_id,
                        }
                    )

                reservations.append(
                    {
                        "room_id": room_id,
                        "arrival_hour": value["arrival_hour"],
                        "ota_reservation_code": value["channel_reservation_code"],
                        "ota_locator": ota_locator,
                        "board": board,
                        "occupancy": occupancy or 1,
                        "children": children or 0,
                        "rate_id": room_rate_id,
                        "customer_notes": customer_notes,
                        "lines": lines,
                        "id_channel": id_channel,
                        "ota_tourist_tax_included": (
                            id_channel == 2 and self._tourist_tax_included(room)
                        ),
                    }
                )
            value["reservations"] = reservations
        return values

    def _get_default_occupancy(self, room_id):
        """The adults of a room the channel did not say who stays in.

        The price of a room type is given for its default occupancy, so that
        is who the channel sold the room for. Room types priced regardless of
        their occupancy fall back to the one their rooms guarantee.
        """
        import_mapper = self.component(usage="import.mapper")
        room_type = get_room_type(import_mapper, room_id)
        return room_type.default_occupancy or room_type.max_occupancy

    def apply_gross_prices_airbnb(self, room, commission):
        """
        Update 'price' in-place inside room['roomdays'], adding a proportional
        share of the total commission.

        :param room: A single booked_rooms entry (dict with 'roomdays' list).
        :param commission: Total commission amount (float) to be distributed
            proportionally across nights.
        """
        net_prices = [day["price"] for day in room.get("roomdays", [])]
        net_total = sum(net_prices)
        gross_total = net_total + commission

        # Avoid division by zero
        coef = gross_total / net_total if net_total else 1.0

        # Update each day's price to include the proportional commission
        for day in room["roomdays"]:
            day["price"] = round(day["price"] * coef, 2)
        return True

    def _tourist_tax_included(self, room):
        """Whether Booking.com put the tourist tax inside the room rates.

        Booking.com lists the taxes of each room in its ``extracomponents``
        with their name in the language of the account ('IVA', 'Impuesto
        municipal', 'Mehrwertsteuer'...), so they are told apart by how they
        are charged: VAT is never charged per person, a tourist tax per guest
        is. Whether it is part of the rates depends on how the hotel set the
        tax up in Booking.com.
        """
        ancillary = room.get("ancillary")
        if not isinstance(ancillary, dict):
            return False
        return any(
            component.get("amount_included") and component.get("per_person")
            for component in ancillary.get("extracomponents") or []
        )
