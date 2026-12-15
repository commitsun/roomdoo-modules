"""Overrides that report to the watch of a write of the explorer.

Outside a watched write every override calls the original code at once.
"""

from odoo import _, api, models
from odoo.exceptions import UserError

from ..watch import current_watch


class Base(models.AbstractModel):
    _inherit = "base"

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        watch = current_watch()
        if watch is not None:
            watch.note_created(records)
        return records

    def write(self, vals):
        watch = current_watch()
        if watch is not None:
            watch.note_written(self, vals.keys())
        return super().write(vals)

    def unlink(self):
        watch = current_watch()
        if watch is not None:
            watch.note_deleted(self)
        return super().unlink()


class PmsNotificationMixin(models.AbstractModel):
    # Event rules send emails and WhatsApp messages synchronously, inside the
    # create and the write of folios, reservations, invoices and payments.
    _inherit = "pms.notification.mixin"

    def _pms_notification_process_event_rule(
        self,
        rec,
        rule,
        prop,
        event_type,
        changed_fields=None,
        pre_domain_matches=None,
    ):
        watch = current_watch()
        if watch is None or not watch.silenced:
            return super()._pms_notification_process_event_rule(
                rec=rec,
                rule=rule,
                prop=prop,
                event_type=event_type,
                changed_fields=changed_fields,
                pre_domain_matches=pre_domain_matches,
            )
        if self._pms_notification_should_skip_event_rule(
            rec=rec,
            rule=rule,
            prop=prop,
            event_type=event_type,
            changed_fields=changed_fields,
            pre_domain_matches=pre_domain_matches,
        ):
            return None
        watch.rules.append(
            {
                "rule": rule.sudo().display_name,
                "rule_id": rule.id,
                "event": event_type,
                "channel": rule.sudo().channel,
                "model": rec._name,
                "record_id": rec.id,
            }
        )
        return None


class BaseAutomation(models.Model):
    # Automated actions defined in the database run on the create and the
    # write of any model, and can send emails.
    _inherit = "base.automation"

    def _process(self, records, domain_post=None):
        watch = current_watch()
        if watch is None or not watch.silenced:
            return super()._process(records, domain_post=domain_post)
        done = self._context.get("__action_done", {}).get(self, records.browse())
        pending = records - done
        if pending:
            watch.automations.append(
                {
                    "automation": self.sudo().name,
                    "automation_id": self.id,
                    "model": pending._name,
                    "record_ids": pending.ids,
                }
            )
        return None


def _note_sequence(sequence):
    watch = current_watch()
    if watch is None or watch.mode == "apply" or sequence.implementation != "standard":
        return
    if watch.note_sequence(sequence):
        raise UserError(
            _(
                "Simulation stopped: the change would spend a number of the "
                "sequence %s, which must not have gaps, and a simulation cannot "
                "give it back. Nothing was saved."
            )
            % (sequence.code or sequence.name)
        )


class IrSequence(models.Model):
    _inherit = "ir.sequence"

    def _next_do(self):
        _note_sequence(self)
        return super()._next_do()


class IrSequenceDateRange(models.Model):
    _inherit = "ir.sequence.date_range"

    def _next(self):
        _note_sequence(self.sequence_id)
        return super()._next()
