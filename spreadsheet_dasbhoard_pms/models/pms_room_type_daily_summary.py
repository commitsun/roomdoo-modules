from odoo import api, fields, models
from odoo.fields import Domain

CHANNEL_FIELD = "sale_channel_id"
RATIO_FIELDS = ("adr", "revpar", "occupancy")
RATIO_TOTALS = ("total_revenue:sum", "rooms_sold:sum", "number_of_rooms:sum")
INVENTORY_ROWS = Domain("row_type", "=", "inventory")
SALES_ROWS = Domain("row_type", "=", "sales")


def _field_name(spec):
    """Field of a groupby, aggregate or domain path: 'day:month', 'adr:sum'."""
    return spec.split(":")[0].split(".")[0]


def _splits_by_channel(domain, groupby):
    return any(_field_name(spec) == CHANNEL_FIELD for spec in groupby) or any(
        _field_name(condition.field_expr) == CHANNEL_FIELD
        for condition in domain.iter_conditions()
    )


def _inventory_domain(domain):
    return (
        domain.map_conditions(
            lambda condition: Domain.TRUE
            if _field_name(condition.field_expr) == CHANNEL_FIELD
            else condition
        )
        & INVENTORY_ROWS
    )


def _order_for(order, grouping_sets, sets):
    """Drop from the order the groupbys of the grouping sets left out."""
    if not order:
        return order
    left_out = {spec for groupby in grouping_sets for spec in groupby} - {
        spec for groupby in sets for spec in groupby
    }
    return ",".join(
        term for term in order.split(",") if term.split()[0] not in left_out
    )


def _query_aggregates(aggregates):
    """Add the totals the ratios are computed from."""
    if not any(_field_name(spec) in RATIO_FIELDS for spec in aggregates):
        return aggregates
    return aggregates + tuple(spec for spec in RATIO_TOTALS if spec not in aggregates)


def _with_inventory(groupby, aggregates, sales_rows, inventory_rows):
    """Give each sales group the rooms available of its inventory group,
    matched on every groupby but the sale channel."""
    key_indexes = [
        index
        for index, spec in enumerate(groupby)
        if _field_name(spec) != CHANNEL_FIELD
    ]
    rooms_indexes = [
        len(groupby) + index
        for index, spec in enumerate(aggregates)
        if _field_name(spec) == "number_of_rooms"
    ]
    inventory = {
        tuple(row[index] for index in key_indexes): row for row in inventory_rows
    }
    rows = []
    for row in sales_rows:
        inventory_row = inventory.get(tuple(row[index] for index in key_indexes))
        if inventory_row:
            row = list(row)
            for index in rooms_indexes:
                row[index] = inventory_row[index]
            row = tuple(row)
        rows.append(row)
    return rows


def _with_ratios(groupby, aggregates, query_aggregates, rows):
    """Compute ADR, occupancy and RevPAR from the totals of each group, and
    drop the totals added for them."""
    ratio_indexes = [
        (len(groupby) + index, _field_name(spec))
        for index, spec in enumerate(aggregates)
        if _field_name(spec) in RATIO_FIELDS
    ]
    if not ratio_indexes:
        return rows
    totals_indexes = [
        len(groupby) + query_aggregates.index(spec) for spec in RATIO_TOTALS
    ]
    width = len(groupby) + len(aggregates)
    result = []
    for row in rows:
        revenue, sold, available = (row[index] or 0 for index in totals_indexes)
        adr = revenue / sold if sold else 0.0
        occupancy = sold / available * 100 if available else 0.0
        ratios = {
            "adr": adr,
            "occupancy": occupancy,
            "revpar": adr * occupancy / 100,
        }
        row = list(row[:width])
        for index, field_name in ratio_indexes:
            row[index] = ratios[field_name]
        result.append(tuple(row))
    return result


class HotelRoomTypeDailySummary(models.Model):
    _name = "hotel.room.type.daily.summary"
    _description = "Hotel Room Type Daily Summary"
    _auto = False

    day = fields.Date(string="Day", readonly=True)
    pms_property_id = fields.Many2one("pms.property", string="Hotel", readonly=True)
    type_id = fields.Many2one("pms.room.type", string="Room Type", readonly=True)
    number_of_rooms = fields.Integer(string="Rooms Available", readonly=True)
    rooms_sold = fields.Integer(string="Rooms Sold", readonly=True)
    total_revenue = fields.Monetary(string="Total Revenue", readonly=True)
    currency_id = fields.Many2one("res.currency", readonly=True)
    sale_channel_id = fields.Many2one("pms.sale.channel", readonly=True)
    row_type = fields.Selection(
        [("inventory", "Inventory"), ("sales", "Sales")],
        string="Row Type",
        readonly=True,
    )

    adr = fields.Monetary(string="ADR")
    revpar = fields.Monetary(string="RevPAR")
    occupancy = fields.Float(string="Occupancy")

    @api.model
    def init(self):
        res = super().init()
        self.env.cr.execute("""
        CREATE OR REPLACE VIEW hotel_room_type_daily_summary AS
        WITH date_range AS (
            SELECT generate_series(
                (SELECT MIN(create_date)::date FROM pms_room),
                (SELECT MAX(date) FROM pms_reservation_line),
                interval '1 day'
            )::date AS day
        ),
        latest_type AS (
            SELECT
                r.id AS room_id,
                r.pms_property_id,
                d.day,
                COALESCE(
                    (
                        SELECT h.new_type_id
                        FROM pms_room_history h
                        WHERE h.room_id = r.id
                        AND h.change_date <= d.day
                        ORDER BY h.change_date DESC
                        LIMIT 1
                    ),
                    r.room_type_id
                ) AS type_id
            FROM pms_room r
            CROSS JOIN date_range d
            WHERE r.create_date::date <= d.day
            AND (r.remove_date IS NULL OR r.remove_date > d.day)
        ),
        room_inventory AS (
            SELECT
                day,
                pms_property_id,
                type_id,
                COUNT(room_id) AS number_of_rooms
            FROM latest_type
            GROUP BY day, pms_property_id, type_id
        ),
        sold_reservations AS (
            -- Only normal reservations are sold rooms: out of service and
            -- staff reservations occupy a room but are not sales.
            -- revenue_ratio turns price_day_total (which carries the tax when
            -- the room tax is price-included) into revenue without taxes,
            -- reusing the subtotal already computed on the reservation. The
            -- system parameter spreadsheet_dasbhoard_pms.revenue_with_taxes
            -- keeps the taxes included in the price instead; it is read on
            -- every query, so switching it needs no module update.
            SELECT
                res.id AS reservation_id,
                CASE
                    WHEN (
                        SELECT value
                        FROM ir_config_parameter
                        WHERE key = 'spreadsheet_dasbhoard_pms.revenue_with_taxes'
                    ) IN ('True', 'true', '1')
                    THEN 1
                    WHEN SUM(rl.price) - COALESCE(res.discount, 0) <> 0
                    THEN COALESCE(res.price_subtotal, 0)
                        / (SUM(rl.price) - COALESCE(res.discount, 0))
                    ELSE 0
                END AS revenue_ratio
            FROM pms_reservation res
            JOIN pms_reservation_line rl
            ON rl.reservation_id = res.id
            WHERE res.state NOT IN ('cancel', 'draft')
            AND res.reservation_type = 'normal'
            GROUP BY res.id
        ),
        rooms_sold AS (
            SELECT
                rl.date AS day,
                rl.currency_id as currency_id,
                res.pms_property_id,
                res.room_type_id AS type_id,
                COUNT(*) AS rooms_sold,
                SUM(rl.price_day_total * sr.revenue_ratio) AS total_revenue,
                rl.sale_channel_id
            FROM pms_reservation_line rl
            JOIN pms_reservation res
            ON rl.reservation_id = res.id
            JOIN sold_reservations sr
            ON sr.reservation_id = res.id
            WHERE rl.is_reselling is not TRUE
            GROUP BY
                rl.date,
                res.pms_property_id,
                res.room_type_id,
                rl.currency_id,
                rl.sale_channel_id
        )
        SELECT
            ROW_NUMBER() OVER (
                ORDER BY inv.day, inv.pms_property_id, inv.type_id, 1
            ) AS id,
            inv.day,
            inv.pms_property_id,
            inv.type_id,
            inv.number_of_rooms,
            0 AS rooms_sold,
            0::decimal AS total_revenue,
            (SELECT id FROM res_currency WHERE name = 'EUR' LIMIT 1) as currency_id,
            NULL AS sale_channel_id,
            'inventory'::text AS row_type,
            0::float AS adr,
            0::float AS revpar,
            0::float AS occupancy
        FROM room_inventory inv

        UNION ALL
        SELECT
            ROW_NUMBER() OVER (
                ORDER BY
                    sold.day,
                    sold.pms_property_id,
                    sold.type_id,
                    sold.sale_channel_id
            ) + (SELECT COUNT(*) FROM room_inventory) AS id,
            sold.day,
            sold.pms_property_id,
            sold.type_id,
            0 AS number_of_rooms,
            sold.rooms_sold,
            sold.total_revenue,
            sold.currency_id,
            sold.sale_channel_id,
            'sales'::text AS row_type,
            0::float AS adr,
            0::float AS revpar,
            0::float AS occupancy
        FROM rooms_sold sold;
        """)
        return res

    # The view has one row per day and room type with the rooms available
    # (inventory) and one per day, room type and sale channel with the rooms
    # sold and their revenue (sales). The groups the dashboards read are
    # fixed here, where the charts (_read_group) and the pivots
    # (_read_grouping_sets) get them:
    # - grouped or filtered by sale channel, inventory rows (which have no
    #   channel) would fall out of every channel group, so they are read apart
    #   without the channel and each sales group takes the rooms available of
    #   its inventory group;
    # - ADR, occupancy and RevPAR are ratios that cannot be summed, so they
    #   are computed from the totals of each group.

    @api.model
    def _read_group(
        self,
        domain,
        groupby=(),
        aggregates=(),
        having=(),
        offset=0,
        limit=None,
        order=None,
    ):
        domain = Domain(domain)
        groupby = tuple(groupby)
        aggregates = tuple(aggregates)
        query_aggregates = _query_aggregates(aggregates)
        if _splits_by_channel(domain, groupby):
            inventory_rows = super()._read_group(
                _inventory_domain(domain),
                groupby,
                query_aggregates,
                order=order,
            )
            sales_rows = super()._read_group(
                domain & SALES_ROWS,
                groupby,
                query_aggregates,
                having=having,
                offset=offset,
                limit=limit,
                order=order,
            )
            rows = _with_inventory(
                groupby, query_aggregates, sales_rows, inventory_rows
            )
        else:
            rows = super()._read_group(
                domain,
                groupby,
                query_aggregates,
                having=having,
                offset=offset,
                limit=limit,
                order=order,
            )
        return _with_ratios(groupby, aggregates, query_aggregates, rows)

    @api.model
    def _read_grouping_sets(self, domain, grouping_sets, aggregates=(), order=None):
        domain = Domain(domain)
        grouping_sets = [tuple(groupby) for groupby in grouping_sets]
        aggregates = tuple(aggregates)
        query_aggregates = _query_aggregates(aggregates)
        result = [None] * len(grouping_sets)
        for split in (False, True):
            indexes = [
                index
                for index, groupby in enumerate(grouping_sets)
                if _splits_by_channel(domain, groupby) == split
            ]
            if not indexes:
                continue
            sets = [grouping_sets[index] for index in indexes]
            sets_order = _order_for(order, grouping_sets, sets)
            if split:
                inventory_rows = super()._read_grouping_sets(
                    _inventory_domain(domain),
                    sets,
                    query_aggregates,
                    order=sets_order,
                )
                sales_rows = super()._read_grouping_sets(
                    domain & SALES_ROWS, sets, query_aggregates, order=sets_order
                )
                rows_list = [
                    _with_inventory(groupby, query_aggregates, sales, inventory)
                    for groupby, sales, inventory in zip(
                        sets, sales_rows, inventory_rows, strict=True
                    )
                ]
            else:
                rows_list = super()._read_grouping_sets(
                    domain, sets, query_aggregates, order=sets_order
                )
            for index, groupby, rows in zip(indexes, sets, rows_list, strict=True):
                result[index] = _with_ratios(
                    groupby, aggregates, query_aggregates, rows
                )
        return result
