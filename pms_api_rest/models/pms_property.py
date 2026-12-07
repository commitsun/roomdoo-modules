import datetime
import json
import logging
from datetime import timedelta

import requests

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools.translate import _

_logger = logging.getLogger(__name__)

# API client field holding the endpoint of each push call type
PMS_API_ENDPOINT_FIELDS = {
    "availability": "url_endpoint_availability",
    "prices": "url_endpoint_prices",
    "restrictions": "url_endpoint_rules",
}


class PmsProperty(models.Model):
    _inherit = "pms.property"

    cleaning_mode = fields.Selection(
        selection=[
            ("per_stay", "Per stay (dirty on checkout)"),
            ("daily", "Daily (dirty every morning by cron)"),
        ],
        string="Housekeeping Mode",
        default="per_stay",
        required=True,
        help=(
            "How rooms are flagged as dirty:\n"
            " * Per stay: a room becomes dirty only when its reservation is "
            "checked out (default — apartments).\n"
            " * Daily: a daily cron also flags as dirty every room whose "
            "reservation occupied it the previous night (hotels, daily "
            "housekeeping)."
        ),
    )

    color_option_config = fields.Selection(
        string="Color Option Configuration",
        help="Configuration of the color code for the planning.",
        selection=[("simple", "Simple"), ("advanced", "Advanced")],
        default="simple",
    )

    simple_out_color = fields.Char(
        string="Reservations Outside",
        help="Color for done reservations in the planning.",
        default="rgba(94,208,236)",
    )

    simple_in_color = fields.Char(
        string="Reservations Inside",
        help="Color for onboard and departure_delayed reservations in the planning.",
        default="rgba(0,146,183)",
    )

    simple_future_color = fields.Char(
        string="Future Reservations",
        help=(
            "Color for confirm, arrival_delayed and draft reservations in "
            "the planning."
        ),
        default="rgba(1,182,227)",
    )

    pre_reservation_color = fields.Char(
        string="Pre-Reservation",
        help="Color for draft reservations in the planning.",
        default="rgba(162,70,128)",
    )

    confirmed_reservation_color = fields.Char(
        string="Confirmed Reservation",
        default="rgba(30,158,217)",
        help="Color for confirm reservations in the planning.",
    )

    paid_reservation_color = fields.Char(
        string="Paid Reservation",
        help="Color for done paid reservations in the planning.",
        default="rgba(126,126,126)",
    )

    on_board_reservation_color = fields.Char(
        string="Checkin",
        help="Color for onboard not paid reservations in the planning.",
        default="rgba(255,64,64)",
    )

    paid_checkin_reservation_color = fields.Char(
        string="Paid Checkin",
        help="Color for onboard paid reservations in the planning.",
        default="rgba(130,191,7)",
    )

    out_reservation_color = fields.Char(
        string="Checkout",
        help="Color for done not paid reservations in the planning.",
        default="rgba(88,77,118)",
    )

    staff_reservation_color = fields.Char(
        string="Staff",
        help="Color for staff reservations in the planning.",
        default="rgba(192,134,134)",
    )

    to_assign_reservation_color = fields.Char(
        string="OTA Reservation To Assign",
        help="Color for to_assign reservations in the planning.",
        default="rgba(237,114,46)",
    )

    pending_payment_reservation_color = fields.Char(
        string="Payment Pending",
        help="Color for pending payment reservations in the planning.",
        default="rgba(162,70,137)",
    )

    overpayment_reservation_color = fields.Char(
        string="Overpayment",
        help="Color for pending payment reservations in the planning.",
        default="rgba(4, 95, 118)",
    )

    warning_to_invoice_color = fields.Char(
        string="Warning to Invoice",
        help="Color for reservations with warning to invoice in the planning.",
        default="rgba(117, 77, 77)",
    )

    hotel_image_pms_api_rest = fields.Image(
        string="Hotel image",
        store=True,
    )

    ota_property_settings_ids = fields.One2many(
        string="OTA Property Settings",
        help="OTA Property Settings",
        comodel_name="ota.property.settings",
        inverse_name="pms_property_id",
    )

    ocr_checkin_supplier = fields.Selection(
        string="OCR Checkin Supplier",
        help="Select ocr supplier for checkin documents",
        selection=[],
    )
    channel_currency_id = fields.Many2one(
        string="Channel Currency",
        help="Currency used in the channel",
        comodel_name="res.currency",
    )

    @api.model
    def _cron_mark_rooms_dirty_daily(self):
        """Flag rooms as dirty on properties with daily housekeeping.

        For each property with ``cleaning_mode = 'daily'``, find rooms whose
        reservation_line occupied them the previous night (regardless of
        whether the guest stays another night, is checking out today, or
        has already been checked out) and write ``cleaning_status = 'dirty'``
        if they are not already dirty.
        """
        properties = self.search([("cleaning_mode", "=", "daily")])
        if not properties:
            return
        yesterday = fields.Date.context_today(self) - datetime.timedelta(days=1)
        lines = self.env["pms.reservation.line"].search(
            [
                ("pms_property_id", "in", properties.ids),
                ("date", "=", yesterday),
                ("overnight_room", "=", True),
                (
                    "reservation_id.state",
                    "in",
                    ("onboard", "departure_delayed", "done"),
                ),
                ("room_id", "!=", False),
            ]
        )
        rooms_to_dirty = lines.mapped("room_id").filtered(
            lambda r: r.cleaning_status != "dirty"
        )
        if rooms_to_dirty:
            rooms_to_dirty.write({"cleaning_status": "dirty"})

    # PUSH API NOTIFICATIONS
    def get_payload_avail(self, avails, client):
        self.ensure_one()
        endpoint = client.url_endpoint_availability
        pms_property_id = self.id
        avails_dict = {"pmsPropertyId": pms_property_id, "avails": []}
        room_type_ids = avails.mapped("room_type_id.id")
        property_client_conf = self.env["ota.property.settings"].search(
            [
                ("pms_property_id", "=", self.id),
                ("agency_id", "=", client.partner_id.id),
            ]
        )
        room_types_excluded_ids = property_client_conf.excluded_room_type_ids.ids
        room_type_ids = [
            rid for rid in room_type_ids if rid not in room_types_excluded_ids
        ]
        # The payload is built per client and a client IS an agency, so the
        # inventory is resolved at the agency scope: this is what lets a
        # property put a different number of rooms on sale per OTA.
        avail_dates = avails.mapped("date")
        caps = (
            self.env["pms.inventory.rule"]
            .with_context(
                legacy_availability_plan_id=property_client_conf.main_avail_plan_id.id
            )
            .get_inventory_caps(
                pms_property_id,
                min(avail_dates),
                max(avail_dates),
                room_type_ids=room_type_ids,
                agency_id=client.partner_id.id,
            )
            if room_type_ids and avail_dates
            else {}
        )
        for room_type_id in room_type_ids:
            room_type_avails = sorted(
                avails.filtered(
                    lambda r, rt_id=room_type_id: r.room_type_id.id == rt_id
                ),
                key=lambda r: r.date,
            )
            avail_room_type_index = {}
            for record_avail in room_type_avails:
                cap = caps.get((room_type_id, record_avail.date))
                avail = (
                    record_avail.real_avail
                    if cap is None
                    else min(cap, record_avail.real_avail)
                )
                previus_date = record_avail.date - datetime.timedelta(days=1)
                avail_index = avail_room_type_index.get(previus_date)
                if avail_index and avail_index["avail"] == avail:
                    avail_room_type_index[record_avail.date] = {
                        "date_from": avail_index["date_from"],
                        "date_to": datetime.datetime.strftime(
                            record_avail.date, "%Y-%m-%d"
                        ),
                        "roomTypeId": room_type_id,
                        "avail": avail,
                    }
                    avail_room_type_index.pop(previus_date)
                else:
                    avail_room_type_index[record_avail.date] = {
                        "date_from": datetime.datetime.strftime(
                            record_avail.date, "%Y-%m-%d"
                        ),
                        "date_to": datetime.datetime.strftime(
                            record_avail.date, "%Y-%m-%d"
                        ),
                        "roomTypeId": room_type_id,
                        "avail": avail,
                    }
            avails_dict["avails"].extend(avail_room_type_index.values())
        return avails_dict, endpoint

    def get_payload_prices(self, prices, client):
        self.ensure_one()
        endpoint = client.url_endpoint_prices
        pms_property_id = self.id
        prices_dict = {"pmsPropertyId": pms_property_id, "prices": []}
        product_ids = prices.mapped("product_id.id")
        property_client_conf = self.env["ota.property.settings"].search(
            [
                ("pms_property_id", "=", self.id),
                ("agency_id", "=", client.partner_id.id),
            ]
        )
        room_types_excluded = property_client_conf.excluded_room_type_ids
        product_excluded_ids = room_types_excluded.mapped("product_id.id")
        product_ids = [pid for pid in product_ids if pid not in product_excluded_ids]
        for product_id in product_ids:
            room_type_id = (
                self.env["pms.room.type"].search([("product_id", "=", product_id)]).id
            )
            product_prices = sorted(
                prices.filtered(lambda r, pid=product_id: r.product_id.id == pid),
                key=lambda r: r.date_end_consumption,
            )
            price_product_index = {}
            for price in product_prices:
                previus_date = price.date_end_consumption - datetime.timedelta(days=1)
                price_index = price_product_index.get(previus_date)
                # HOTFIX TO CONVERT PRICE IN PROPERTY CHANNEL CURRENCY
                fixed_price = price.fixed_price
                if self.channel_currency_id:
                    fixed_price = (
                        price.fixed_price
                        * self.channel_currency_id.rate
                        / self.env.company.currency_id.rate
                    )
                if price_index and round(price_index["price"], 2) == round(
                    fixed_price, 2
                ):
                    price_product_index[price.date_end_consumption] = {
                        "date_from": price_index["date_from"],
                        "date_to": datetime.datetime.strftime(
                            price.date_end_consumption, "%Y-%m-%d"
                        ),
                        "roomTypeId": room_type_id,
                        "price": fixed_price,
                    }
                    price_product_index.pop(previus_date)
                else:
                    price_product_index[price.date_end_consumption] = {
                        "date_from": datetime.datetime.strftime(
                            price.date_end_consumption, "%Y-%m-%d"
                        ),
                        "date_to": datetime.datetime.strftime(
                            price.date_end_consumption, "%Y-%m-%d"
                        ),
                        "roomTypeId": room_type_id,
                        "price": fixed_price,
                    }
            prices_dict["prices"].extend(price_product_index.values())
        return prices_dict, endpoint

    def get_payload_rules(self, rules, client):
        self.ensure_one()
        endpoint = client.url_endpoint_rules
        pms_property_id = self.id
        rules_dict = {"pmsPropertyId": pms_property_id, "rules": []}
        room_type_ids = rules.mapped("room_type_id.id")
        property_client_conf = self.env["ota.property.settings"].search(
            [
                ("pms_property_id", "=", self.id),
                ("agency_id", "=", client.partner_id.id),
            ]
        )
        room_types_excluded_ids = property_client_conf.excluded_room_type_ids.ids
        room_type_ids = [
            rid for rid in room_type_ids if rid not in room_types_excluded_ids
        ]
        for room_type_id in room_type_ids:
            room_type_rules = sorted(
                rules.filtered(
                    lambda r, rt_id=room_type_id: r.room_type_id.id == rt_id
                ),
                key=lambda r: r.date,
            )
            rules_room_type_index = {}
            for rule in room_type_rules:
                previus_date = rule.date - datetime.timedelta(days=1)
                avail_index = rules_room_type_index.get(previus_date)
                if (
                    avail_index
                    and avail_index["min_stay"] == rule.min_stay
                    and avail_index["max_stay"] == rule.max_stay
                    and avail_index["closed"] == rule.closed
                    and avail_index["closed_arrival"] == rule.closed_arrival
                    and avail_index["closed_departure"] == rule.closed_departure
                ):
                    rules_room_type_index[rule.date] = {
                        "date_from": avail_index["date_from"],
                        "date_to": datetime.datetime.strftime(rule.date, "%Y-%m-%d"),
                        "roomTypeId": room_type_id,
                        "min_stay": rule.min_stay,
                        "max_stay": rule.max_stay,
                        "closed": rule.closed,
                        "closed_arrival": rule.closed_arrival,
                        "closed_departure": rule.closed_departure,
                    }
                    rules_room_type_index.pop(previus_date)
                else:
                    rules_room_type_index[rule.date] = {
                        "date_from": datetime.datetime.strftime(rule.date, "%Y-%m-%d"),
                        "date_to": datetime.datetime.strftime(rule.date, "%Y-%m-%d"),
                        "roomTypeId": room_type_id,
                        "min_stay": rule.min_stay,
                        "max_stay": rule.max_stay,
                        "closed": rule.closed,
                        "closed_arrival": rule.closed_arrival,
                        "closed_departure": rule.closed_departure,
                    }
            rules_dict["rules"].extend(rules_room_type_index.values())
        return rules_dict, endpoint

    def pms_api_push_payload(self, payload, endpoint, client):
        token = client.external_public_token
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "accept": "text/json",
        }
        response = requests.post(
            endpoint,
            headers=headers,
            data=json.dumps(payload),
            timeout=30,
        )
        return response

    @api.model
    def _api_client_main_plan_id(self, pms_property_id, client):
        return (
            self.env["ota.property.settings"]
            .sudo()
            .search(
                [
                    ("pms_property_id", "=", pms_property_id),
                    ("agency_id", "=", client.partner_id.id),
                ],
                limit=1,
            )
            .main_avail_plan_id.id
        )

    def generate_availability_json(
        self, date_from, date_to, pms_property_id, room_type_id, client
    ):
        avail_data = []
        current_avail = None
        current_date_from = None
        current_date_to = None
        all_dates = [
            date_from + datetime.timedelta(days=x)
            for x in range((date_to - date_from).days + 1)
        ]
        # Resolved at the agency scope: the payload is per client and a
        # client IS an agency. A property that works per plan publishes the
        # main plan of the client, as it did before.
        caps = (
            self.env["pms.inventory.rule"]
            .with_context(
                legacy_availability_plan_id=self._api_client_main_plan_id(
                    pms_property_id, client
                )
            )
            .get_inventory_caps(
                pms_property_id,
                date_from,
                date_to,
                room_type_ids=[room_type_id],
                agency_id=client.partner_id.id,
            )
        )
        real_avail_map = self.env["pms.availability"].get_real_avail_map(
            pms_property_id, date_from, date_to, room_type_ids=[room_type_id]
        )
        for date in all_dates:
            physical = real_avail_map.get((room_type_id, date), 0)
            cap = caps.get((room_type_id, date))
            avail = physical if cap is None else min(cap, physical)
            if current_avail is None:
                current_avail = avail
                current_date_from = date
                current_date_to = date
            elif current_avail == avail:
                current_date_to = date
            else:
                avail_data.append(
                    {
                        "date_from": datetime.datetime.strftime(
                            current_date_from, "%Y-%m-%d"
                        ),
                        "date_to": datetime.datetime.strftime(
                            current_date_to, "%Y-%m-%d"
                        ),
                        "roomTypeId": room_type_id,
                        "avail": current_avail,
                    }
                )
                current_avail = avail
                current_date_from = date
                current_date_to = date
        if current_avail is not None:
            avail_data.append(
                {
                    "date_from": datetime.datetime.strftime(
                        current_date_from, "%Y-%m-%d"
                    ),
                    "date_to": datetime.datetime.strftime(current_date_to, "%Y-%m-%d"),
                    "roomTypeId": room_type_id,
                    "avail": current_avail,
                }
            )
        return avail_data

    # The REST API reports the tourism category of the property and whether
    # its statistics report can be downloaded. Both come from a country's
    # official statistics; localization modules such as pms_api_rest_l10n_es
    # override these hooks.

    def _get_api_ine_category(self):
        """Return the tourism category of the property as a label."""
        return ""

    def _can_download_api_ine_report(self):
        """Return whether the statistics report of the property can be
        downloaded."""
        return False

    def generate_restrictions_json(
        self, date_from, date_to, pms_property_id, room_type_id, client
    ):
        """
        Group by range of dates with the same restrictions
        Output format:
        rules_data: [
                {
                    'date_from': '2023-08-01',
                    'date_to': '2023-08-30',
                    'roomTypeId': 2,
                    'min_stay': 2,
                    'max_stay': 6,
                    'closed': false,
                    'closed_arrival': false,
                    'closed_departure': false
                }
            ]

        The sale restrictions are date ranges a plan can inherit from its
        parent, so the rule of a night is the one the main plan of the client
        resolves for it. Nights no rule covers are not sent, as before, and the
        last run of nights is sent too.
        """
        property_client_conf = self.env["ota.property.settings"].search(
            [
                ("pms_property_id", "=", pms_property_id),
                ("agency_id", "=", client.partner_id.id),
            ]
        )
        availability_plan = property_client_conf.main_avail_plan_id
        if not availability_plan:
            return []
        winner = self.env["pms.availability.plan.rule"]._resolve_rules(
            availability_plan.id,
            pms_property_id,
            date_from,
            date_to,
            room_type_ids=[room_type_id],
        )
        rules_data = []
        run = None
        for offset in range((date_to - date_from).days + 1):
            date = date_from + datetime.timedelta(days=offset)
            rule = winner.get((room_type_id, date))
            values = (
                (
                    rule.min_stay,
                    rule.max_stay,
                    rule.closed,
                    rule.closed_arrival,
                    rule.closed_departure,
                )
                if rule
                else None
            )
            if run and run["values"] == values:
                run["date_to"] = date
                continue
            if run and run["values"] is not None:
                rules_data.append(self._restriction_run_json(run, room_type_id))
            run = {"values": values, "date_from": date, "date_to": date}
        if run and run["values"] is not None:
            rules_data.append(self._restriction_run_json(run, room_type_id))
        return rules_data

    @api.model
    def _restriction_run_json(self, run, room_type_id):
        min_stay, max_stay, closed, closed_arrival, closed_departure = run["values"]
        return {
            "date_from": datetime.datetime.strftime(run["date_from"], "%Y-%m-%d"),
            "date_to": datetime.datetime.strftime(run["date_to"], "%Y-%m-%d"),
            "roomTypeId": room_type_id,
            "min_stay": min_stay,
            "max_stay": max_stay,
            "closed": closed,
            "closed_arrival": closed_arrival,
            "closed_departure": closed_departure,
        }

    def generate_prices_json(
        self, date_from, date_to, pms_property_id, room_type_id, client
    ):
        """
        prices: [
            {
                'date_from': '2023-07-02',
                'date_to': '2023-07-05',
                'roomTypeId': 2,
                'price': 50
            }
        ]
        """
        all_dates = [
            date_from + datetime.timedelta(days=x)
            for x in range((date_to - date_from).days + 1)
        ]
        product = self.env["pms.room.type"].browse(room_type_id).product_id
        property_client_conf = self.env["ota.property.settings"].search(
            [
                ("pms_property_id", "=", pms_property_id),
                ("agency_id", "=", client.partner_id.id),
            ]
        )
        pms_property = self.env["pms.property"].browse(pms_property_id)
        pricelist = property_client_conf.main_pricelist_id
        prices_data = []
        current_price = None
        current_date_from = None
        current_date_to = None
        for index, date in enumerate(all_dates):
            base_price = pricelist._get_product_price(
                product=product,
                quantity=1,
                product_uom=product.uom_id,
                consumption_date=date,
                pms_property_id=pms_property_id,
            )
            price = round(
                self.env["account.tax"]._fix_tax_included_price_company(
                    base_price,
                    product.taxes_id,
                    product.taxes_id,
                    pms_property.company_id,
                ),
                2,
            )
            # HOTFIX TO CONVERT PRICE IN PROPERTY CHANNEL CURRENCY
            if pms_property.channel_currency_id:
                price = round(
                    price
                    * pms_property.channel_currency_id.rate
                    / pms_property.company_id.currency_id.rate,
                    2,
                )
            if current_price is None:
                current_price = price
                current_date_from = date
                current_date_to = date
            elif current_price == price and index < len(all_dates) - 1:
                current_date_to = date
            else:
                prices_data.append(
                    {
                        "date_from": datetime.datetime.strftime(
                            current_date_from, "%Y-%m-%d"
                        ),
                        "date_to": datetime.datetime.strftime(
                            current_date_to, "%Y-%m-%d"
                        ),
                        "roomTypeId": room_type_id,
                        "price": current_price,
                    }
                )
                current_price = price
                current_date_from = date
                current_date_to = date
        if current_price is not None:
            prices_data.append(
                {
                    "date_from": datetime.datetime.strftime(
                        current_date_from, "%Y-%m-%d"
                    ),
                    "date_to": datetime.datetime.strftime(current_date_to, "%Y-%m-%d"),
                    "roomTypeId": room_type_id,
                    "price": current_price,
                }
            )
        return prices_data

    def pms_api_push_window(
        self,
        call_type,
        date_from,
        date_to,
        room_type_ids=None,
        availability_plan_id=None,
        retry=False,
    ):
        """Push a window of availability or restrictions to the API clients.

        What the channel connector exports in real time goes to the API clients
        of the property too (Neobookings), as the per-night bindings did before
        availability and restrictions were exported by window. A client gets it
        when it has the endpoint of the call type and an OTA configuration for
        the property, and the restrictions only when the plan exported is its
        main plan.

        A client that fails is logged and the other clients still get the
        push. With ``retry`` (the job that exported the window), a network
        failure raises a retryable error instead, so the job runs again and
        the change is not lost.
        """
        self.ensure_one()
        endpoint_field = PMS_API_ENDPOINT_FIELDS[call_type]
        if call_type == "availability":
            builder, key_data = self.generate_availability_json, "avails"
        elif call_type == "restrictions":
            builder, key_data = self.generate_restrictions_json, "rules"
        else:
            raise ValidationError(_("Invalid call type"))
        date_from = max(date_from, fields.Date.context_today(self))
        if date_to < date_from:
            return
        clients = (
            self.env["res.users"]
            .sudo()
            .search(
                [("pms_api_client", "=", True), ("pms_property_ids", "in", self.id)]
            )
            .filtered(endpoint_field)
        )
        for client in clients:
            conf = (
                self.env["ota.property.settings"]
                .sudo()
                .search(
                    [
                        ("pms_property_id", "=", self.id),
                        ("agency_id", "=", client.partner_id.id),
                    ],
                    limit=1,
                )
            )
            if not conf:
                continue
            if (
                call_type == "restrictions"
                and availability_plan_id
                and conf.main_avail_plan_id.id != availability_plan_id
            ):
                continue
            if room_type_ids is None:
                client_room_type_ids = (
                    self.env["pms.room"]
                    .search([("pms_property_id", "=", self.id)])
                    .mapped("room_type_id")
                    .ids
                )
            else:
                client_room_type_ids = list(room_type_ids)
            excluded = set(conf.excluded_room_type_ids.ids)
            client_room_type_ids = [
                rid for rid in client_room_type_ids if rid not in excluded
            ]
            if not client_room_type_ids:
                continue
            endpoint = client[endpoint_field]
            # The client cannot process a long range in one message (see
            # pms_api_push_batch): windows of at most one month.
            reached = True
            window_from = date_from
            while reached and window_from <= date_to:
                window_to = min(window_from + timedelta(days=29), date_to)
                data = []
                for room_type_id in client_room_type_ids:
                    data.extend(
                        builder(
                            date_from=window_from,
                            date_to=window_to,
                            pms_property_id=self.id,
                            room_type_id=room_type_id,
                            client=client,
                        )
                    )
                for batch_start in range(0, len(data), 100):
                    payload = {
                        "pmsPropertyId": self.id,
                        key_data: data[batch_start : batch_start + 100],
                    }
                    response_text, status, reached = self._pms_api_push_send(
                        payload, endpoint, client, retry
                    )
                    self.env["pms.api.log"].sudo().create(
                        {
                            "pms_property_id": self.id,
                            "client_id": client.id,
                            "request": payload,
                            "response": response_text,
                            "status": status,
                            "request_date": fields.Datetime.now(),
                            "method": "PUSH",
                            "endpoint": endpoint,
                            "target_date_from": window_from,
                            "target_date_to": window_to,
                            "request_type": call_type,
                            "room_type_ids": [(6, 0, client_room_type_ids)],
                        }
                    )
                    if not reached:
                        # The rest would fail too: on with the next client.
                        break
                window_from = window_to + timedelta(days=1)

    def _pms_api_push_send(self, payload, endpoint, client, retry):
        """Send one push to a client.

        :return: the response as text, the status to log and whether the
            client was reached.
        """
        try:
            response = self.pms_api_push_payload(
                payload=payload, endpoint=endpoint, client=client
            )
        except (
            requests.exceptions.ConnectionError,
            requests.exceptions.Timeout,
        ) as err:
            if retry:
                try:
                    from odoo.addons.queue_job.exception import RetryableJobError
                except ImportError:
                    raise err from None
                raise RetryableJobError(
                    f"PMS API client {client.login} unreachable ({err}), "
                    "job will be retried",
                    seconds=300,
                ) from err
            _logger.error("PMS API push error to %s: %s", endpoint, err)
            return str(err), "error", False
        except requests.exceptions.RequestException as err:
            # Not a network failure (a wrong URL...): retrying would not help
            # and the other clients must still get the push.
            _logger.error("PMS API push error to %s: %s", endpoint, err)
            return str(err), "error", False
        return str(response), "success" if response.ok else "error", True

    @api.model
    def pms_api_push_batch(  # noqa: C901
        self,
        call_type,
        date_from=lambda: datetime.datetime.today().date(),
        date_to=lambda: datetime.datetime.today().date() + datetime.timedelta(days=365),
        filter_room_type_id=False,
        pms_property_codes=False,
        client=False,
    ):
        if client:
            clients = client
        else:
            clients = self.env["res.users"].search([("pms_api_client", "=", True)])
        # A client without an endpoint for this call type does not receive it
        endpoint_field = PMS_API_ENDPOINT_FIELDS.get(call_type)
        if endpoint_field:
            clients = clients.filtered(endpoint_field)
            if not clients:
                return
        room_type_ids = []
        endpoint = ""
        response = None
        _logger.info("PMS API push batch")
        if isinstance(date_from, str):
            date_from = datetime.datetime.strptime(date_from, "%Y-%m-%d").date()
            if date_from < datetime.datetime.today().date():
                date_from = datetime.datetime.today().date()
        if isinstance(date_to, str):
            date_to = datetime.datetime.strptime(date_to, "%Y-%m-%d").date()
            if date_to <= date_from:
                date_to = date_from
        # The api client (e.g. Neobookings) cannot process a long range in a
        # single message: split it into windows of at most one month, pushed
        # sequentially (records within each window are batched to <=100 below).
        if (date_to - date_from).days > 30:
            window_from = date_from
            while window_from <= date_to:
                window_to = min(window_from + timedelta(days=29), date_to)
                self.pms_api_push_batch(
                    call_type,
                    window_from,
                    window_to,
                    filter_room_type_id=filter_room_type_id,
                    pms_property_codes=pms_property_codes,
                    client=client,
                )
                window_from = window_to + timedelta(days=1)
            return
        for client in clients:
            if not pms_property_codes:
                pms_properties = client.pms_property_ids
            else:
                pms_properties = self.env["pms.property"].search(
                    [
                        ("pms_property_code", "in", pms_property_codes),
                        ("id", "in", client.pms_property_ids.ids),
                    ]
                )
            for pms_property in pms_properties:
                try:
                    property_client_conf = (
                        self.env["ota.property.settings"]
                        .sudo()
                        .search(
                            [
                                ("pms_property_id", "=", pms_property.id),
                                ("agency_id", "=", client.partner_id.id),
                            ]
                        )
                    )
                    if not property_client_conf or (
                        filter_room_type_id
                        and filter_room_type_id
                        in (property_client_conf.excluded_room_type_ids.ids)
                    ):
                        continue
                    room_type_ids = (
                        [filter_room_type_id]
                        if filter_room_type_id
                        else self.env["pms.room"]
                        .search([("pms_property_id", "=", pms_property.id)])
                        .mapped("room_type_id")
                        .filtered(
                            lambda r, conf=property_client_conf: r.id
                            not in conf.excluded_room_type_ids.ids
                        )
                        .ids
                    )
                    payload = {
                        "pmsPropertyId": pms_property.id,
                    }
                    data = []
                    for room_type_id in room_type_ids:
                        if call_type == "availability":
                            endpoint = client.url_endpoint_availability
                            data.extend(
                                pms_property.generate_availability_json(
                                    date_from=date_from,
                                    date_to=date_to,
                                    pms_property_id=pms_property.id,
                                    room_type_id=room_type_id,
                                    client=client,
                                )
                            )
                            key_data = "avails"
                        elif call_type == "restrictions":
                            endpoint = client.url_endpoint_rules
                            data.extend(
                                pms_property.generate_restrictions_json(
                                    date_from=date_from,
                                    date_to=date_to,
                                    pms_property_id=pms_property.id,
                                    room_type_id=room_type_id,
                                    client=client,
                                )
                            )
                            key_data = "rules"
                        elif call_type == "prices":
                            endpoint = client.url_endpoint_prices
                            data.extend(
                                pms_property.generate_prices_json(
                                    date_from=date_from,
                                    date_to=date_to,
                                    pms_property_id=pms_property.id,
                                    room_type_id=room_type_id,
                                    client=client,
                                )
                            )
                            key_data = "prices"
                        else:
                            raise ValidationError(_("Invalid call type"))
                    for batch_start in range(0, len(data), 100):
                        payload = {
                            "pmsPropertyId": pms_property.id,
                            key_data: data[batch_start : batch_start + 100],
                        }
                        response = self.pms_api_push_payload(payload, endpoint, client)
                        _logger.info(
                            f"""PMS API push batch response to
                            {endpoint}: {response.status_code} - {response.text}"""
                        )
                    self.invalidate_model()
                    if data:
                        response_str = str(response)
                        status = "success" if response.ok else "error"
                    else:
                        # Nothing was sent: neither a response to log nor the
                        # response of the previous client.
                        response_str = "empty payload - nothing to push"
                        status = "success"
                    self.env["pms.api.log"].sudo().create(
                        {
                            "pms_property_id": pms_property.id,
                            "client_id": client.id,
                            "request": payload,
                            "response": response_str,
                            "status": status,
                            "request_date": fields.Datetime.now(),
                            "method": "PUSH",
                            "endpoint": endpoint,
                            "target_date_from": date_from,
                            "target_date_to": date_to,
                            "request_type": call_type,
                            "room_type_ids": room_type_ids,
                        }
                    )
                except Exception as e:
                    _logger.error(f"""PMS API push batch error: {e}""")
                    self.env["pms.api.log"].sudo().create(
                        {
                            "pms_property_id": pms_property.id,
                            "client_id": client.id,
                            "request": payload,
                            "response": str(e),
                            "status": "error",
                            "request_date": fields.Datetime.now(),
                            "method": "PUSH",
                            "endpoint": endpoint,
                            "target_date_from": date_from,
                            "target_date_to": date_to,
                            "request_type": call_type,
                            "room_type_ids": room_type_ids,
                        }
                    )

    def get_roomdoo_app_menu(self):
        """Get Roomdoo App Menu for the property."""
        self.ensure_one()
        return self.env["roomdoo.app.menu"].search(
            [
                "|",
                ("property_ids", "=", False),
                ("property_ids", "in", self._ids),
                ("support_url", "=", False),
            ]
        )

    def get_roomdoo_support_url(self):
        """Get Roomdoo Support URL for the property."""
        self.ensure_one()

        support_url = self.env["roomdoo.app.menu"].search(
            [
                ("property_ids", "in", self._ids),
                ("support_url", "=", True),
            ],
            limit=1,
        )
        if not support_url:
            support_url = self.env["roomdoo.app.menu"].search(
                [
                    ("property_ids", "=", False),
                    ("support_url", "=", True),
                ],
                limit=1,
            )
        return support_url

    @api.model
    def pms_cron_rule_push(self):
        """Push the restrictions changed in the last minutes to the API clients.

        The rules are date ranges, so what goes out is the window each changed
        range covers from today on, as the main plan of the client resolves it.
        """
        api_clients = (
            self.env["res.users"]
            .search([("pms_api_client", "=", True)])
            .filtered("url_endpoint_rules")
        )
        if not api_clients:
            return
        today = fields.Date.today()
        rules_to_export = self.env["pms.availability.plan.rule"].search(
            [
                ("date_to", ">=", today),
                ("pms_property_id", "in", api_clients.mapped("pms_property_ids").ids),
                ("write_date", ">", fields.Datetime.now() - timedelta(minutes=10)),
            ]
        )
        for pms_property in rules_to_export.mapped("pms_property_id"):
            property_rules = rules_to_export.filtered(
                lambda r, _p=pms_property: r.pms_property_id == _p
            )
            for plan in property_rules.mapped("availability_plan_id"):
                plan_rules = property_rules.filtered(
                    lambda r, _plan=plan: r.availability_plan_id == _plan
                )
                pms_property.pms_api_push_window(
                    "restrictions",
                    max(min(plan_rules.mapped("date_from")), today),
                    max(plan_rules.mapped("date_to")),
                    room_type_ids=plan_rules.mapped("room_type_id").ids,
                    availability_plan_id=plan.id,
                )
