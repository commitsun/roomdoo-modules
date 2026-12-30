# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from urllib.parse import urlsplit

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

# Every booking made in the period is read to count them: a day at most
MAX_QUOTA_MINUTES = 1440
DEFAULT_PORTS = {"http": 80, "https": 443}


def normalize_origin(value):
    """The origin of a website as browsers send it in the Origin header:
    scheme://host[:port], in lowercase, the host in IDNA and without the
    default port of the scheme. None when the value is no origin, such as
    a URL with a path or "*"."""
    value = (value or "").strip().rstrip("/")
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if (
        scheme not in DEFAULT_PORTS
        or not parts.hostname
        or "@" in parts.netloc
        or parts.path
        or parts.query
        or parts.fragment
    ):
        return None
    host = parts.hostname
    if ":" in host:
        host = f"[{host}]"
    else:
        try:
            host = host.encode("idna").decode("ascii")
        except UnicodeError:
            return None
    if port and port != DEFAULT_PORTS[scheme]:
        return f"{scheme}://{host}:{port}"
    return f"{scheme}://{host}"


class PmsProperty(models.Model):
    _inherit = "pms.property"

    booking_engine_sale_channel_id = fields.Many2one(
        string="Booking Engine Sale Channel",
        help="Sale channel of the web booking engine. When set, the property is "
        "bookable online with the pricelists of this channel available for it.",
        comodel_name="pms.sale.channel",
        domain="[('channel_type', '=', 'direct'), ('is_on_line', '=', True)]",
        ondelete="restrict",
    )
    booking_engine_show_recommended = fields.Boolean(
        string="Recommend Rooms in the Booking Engine",
        help="Suggest the combination of rooms that best fits the guests searched.",
        default=True,
    )
    booking_engine_hold_minutes = fields.Integer(
        string="Booking Engine Hold (minutes)",
        help="Minutes the rooms of a booking stay held while the guest pays at the "
        "gateway. The booking is released if the payment does not arrive by then.",
        default=15,
    )
    booking_engine_allowed_origins = fields.Text(
        string="Booking Engine Allowed Origins",
        help="Origins of the websites the guest can come back to from the payment "
        "gateway, one per line, e.g. https://www.example.com",
    )
    booking_engine_quota_minutes = fields.Integer(
        string="Unpaid Bookings Period (minutes)",
        help="Period the booking engine counts the bookings without payment in, "
        "up to a day: the holds waiting for their payment and the bookings with "
        "nothing paid online whose stay has not ended. A booking stops counting "
        "once it is paid, released or cancelled.",
        default=60,
    )
    booking_engine_quota_per_email = fields.Integer(
        string="Unpaid Bookings per Email",
        help="Bookings without payment the property takes from one email in the "
        "period, counted by mailbox: case, +tags and the dots of Gmail do not "
        "make another one. 0 means no limit.",
        default=3,
    )
    booking_engine_quota_per_ip = fields.Integer(
        string="Unpaid Bookings per IP Address",
        help="Bookings without payment the property takes from one IP address in "
        "the period, an IPv6 address by its /64 network. 0 means no limit. "
        "Behind a proxy, Odoo needs proxy_mode to tell the guests apart.",
        default=10,
    )
    booking_engine_quota_per_property = fields.Integer(
        string="Unpaid Bookings of the Property",
        help="Bookings without payment the property takes in the period, from "
        "all guests. 0 means no limit.",
        default=30,
    )
    booking_engine_quota_room_nights = fields.Integer(
        string="Unpaid Room-Nights per Guest",
        help="Room-nights one email or one IP address can keep without payment, "
        "whenever they were booked: the holds waiting for their payment and the "
        "bookings with nothing paid online whose stay has not ended, the new one "
        "included. At least the largest booking the engine takes, so that any "
        "booking fits alone; 0 means no limit.",
        default=150,
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("booking_engine_allowed_origins"):
                vals["booking_engine_allowed_origins"] = self._normalize_origins(
                    vals["booking_engine_allowed_origins"]
                )
        properties = super().create(vals_list)
        if any(vals.get("booking_engine_allowed_origins") for vals in vals_list):
            self._reset_booking_engine_app()
        return properties

    def write(self, vals):
        if vals.get("booking_engine_allowed_origins"):
            vals = dict(
                vals,
                booking_engine_allowed_origins=self._normalize_origins(
                    vals["booking_engine_allowed_origins"]
                ),
            )
        res = super().write(vals)
        if {"booking_engine_allowed_origins", "active"} & set(vals):
            self._reset_booking_engine_app()
        return res

    def unlink(self):
        had_origins = any(self.mapped("booking_engine_allowed_origins"))
        res = super().unlink()
        if had_origins:
            self._reset_booking_engine_app()
        return res

    @api.constrains("booking_engine_hold_minutes")
    def _check_booking_engine_hold_minutes(self):
        for record in self:
            if record.booking_engine_hold_minutes < 1:
                raise ValidationError(
                    _("The booking engine hold must last at least one minute.")
                )

    @api.constrains(
        "booking_engine_quota_minutes",
        "booking_engine_quota_per_email",
        "booking_engine_quota_per_ip",
        "booking_engine_quota_per_property",
        "booking_engine_quota_room_nights",
    )
    def _check_booking_engine_quota(self):
        # The limits of a single search, which the routers own
        from ..routers.availability import MAX_NIGHTS, MAX_ROOMS

        largest = MAX_ROOMS * MAX_NIGHTS
        for record in self:
            if record.booking_engine_quota_minutes < 1:
                raise ValidationError(
                    _("The unpaid bookings period must last at least one minute.")
                )
            if record.booking_engine_quota_minutes > MAX_QUOTA_MINUTES:
                raise ValidationError(
                    _("The unpaid bookings period can last up to a day (%s minutes).")
                    % MAX_QUOTA_MINUTES
                )
            limits = (
                record.booking_engine_quota_per_email,
                record.booking_engine_quota_per_ip,
                record.booking_engine_quota_per_property,
            )
            if min(limits) < 0:
                raise ValidationError(
                    _("The limits of unpaid bookings cannot be negative.")
                )
            if 0 < record.booking_engine_quota_room_nights < largest:
                raise ValidationError(
                    _(
                        "The unpaid room-nights per guest must be 0 or at least "
                        "%s, the largest booking the engine takes."
                    )
                    % largest
                )

    @api.constrains("booking_engine_allowed_origins")
    def _check_booking_engine_allowed_origins(self):
        """An origin the browser never sends would never match: a path, a
        default port written out or "*" would leave the website without CORS
        and without its return URL, with nothing to tell why."""
        for record in self:
            for line in (record.booking_engine_allowed_origins or "").splitlines():
                if line.strip() and not normalize_origin(line):
                    raise ValidationError(
                        _(
                            "%s is not the origin of a website. Write the scheme, "
                            "the host and, only when it is not the default one, "
                            "the port, e.g. https://www.example.com"
                        )
                        % line.strip()
                    )

    @api.model
    def _normalize_origins(self, value):
        """The origins of the text, one per line, as browsers send them. A line
        that is no origin stays as it came, for the constraint to refuse it."""
        origins = []
        for line in (value or "").splitlines():
            if line.strip():
                origin = normalize_origin(line) or line.strip()
                if origin not in origins:
                    origins.append(origin)
        return "\n".join(origins)

    def _get_booking_engine_allowed_origins(self):
        """Origins of the websites of the property. What is no origin, such as
        a value saved before they were checked, allows nothing."""
        self.ensure_one()
        origins = {
            normalize_origin(line)
            for line in (self.booking_engine_allowed_origins or "").splitlines()
        }
        origins.discard(None)
        return origins

    @api.model
    def _get_booking_engine_cors_origins(self):
        """Origins the browser can call the booking engine from: the websites
        of all the properties."""
        origins = set()
        for pms_property in self.sudo().search(
            [("booking_engine_allowed_origins", "!=", False)]
        ):
            origins |= pms_property._get_booking_engine_allowed_origins()
        return sorted(origins)

    @api.model
    def _reset_booking_engine_app(self):
        """Build the app of the booking engine again, in every worker, so that
        it answers the origins of the properties as they are now."""
        self.env["fastapi.endpoint"].sudo()._reset_app()

    @api.constrains("booking_engine_sale_channel_id")
    def _check_booking_engine_sale_channel(self):
        for record in self:
            channel = record.booking_engine_sale_channel_id
            if channel.pms_property_ids and record not in channel.pms_property_ids:
                raise ValidationError(
                    _("The sale channel %(channel)s is not available for %(property)s.")
                    % {"channel": channel.name, "property": record.name}
                )
