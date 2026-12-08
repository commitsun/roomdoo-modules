# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from odoo import fields, models

from ..pms_availability.listener import buffer_property_exports


class PmsReservationLine(models.Model):
    _inherit = "pms.reservation.line"

    def write(self, vals):
        """Stage the night a line leaves before it moves to another date.

        The write event only carries the line after the write, so the
        listener publishes the night the line moved to, not the one it freed.
        Staging goes through the same precommit buffer as the listeners, so
        it only widens the export of the transaction to that night.
        """
        if "date" in vals and not (
            self.env.context.get("no_connector_export")
            or self.env.context.get("connector_no_export")
        ):
            new_date = fields.Date.to_date(vals["date"])
            for line in self:
                if line.date and line.date != new_date:
                    buffer_property_exports(
                        self.env, line.pms_property_id, line.date, line.date
                    )
        return super().write(vals)
