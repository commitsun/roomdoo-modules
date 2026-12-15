import logging
from datetime import datetime, timedelta

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)


class PmsProperty(models.Model):
    _inherit = "pms.property"

    default_invoicing_policy = fields.Selection(
        selection=[
            ("manual", "Manual"),
            ("checkout", "Checkout"),
            ("month_day", "Month Day Invoice"),
        ],
        default="manual",
    )
    invoicing_month_day = fields.Integer(
        help="The day of the month to invoice",
    )
    margin_days_autoinvoice = fields.Integer(
        string="Margin Days",
        help="Days from Checkout to generate the invoice",
    )

    @api.model
    def _get_folio_default_journal(self, partner_invoice_id, room_ids=False):
        self.ensure_one()
        partner = self.env["res.partner"].browse(partner_invoice_id)
        # Partners without enough invoicing data fall back to the simplified
        # journal during autoinvoicing. Partners with a complete fiscal
        # profile keep the normal flow and are billed as nominal invoices.
        if self.env.context.get("autoinvoice") and not (
            partner._check_enought_invoice_data()
        ):
            return self._get_journal(is_simplified_invoice=True, room_ids=room_ids)
        return super()._get_folio_default_journal(partner_invoice_id, room_ids=room_ids)

    @api.model
    def autoinvoicing(self, offset=0, with_delay=False, autocommit=False):
        """
        This method is used to invoicing automatically the folios
        and validate the draft invoices created by the folios
        """
        date_reference = fields.Date.today() - relativedelta(days=offset)
        # REVIEW: We clean the autoinvoice_date of the past draft invoices
        # to avoid blocking the autoinvoicing
        self.clean_date_on_past_draft_invoices(date_reference)
        # 1- Invoicing the folios
        folios = self.env["pms.folio"].search(
            [
                ("sale_line_ids.autoinvoice_date", "=", date_reference),
                ("invoice_status", "=", "to_invoice"),
                ("amount_total", ">", 0),
            ]
        )
        paid_folios = folios.filtered(lambda f: f.pending_amount <= 0)
        unpaid_folios = folios.filtered(lambda f: f.pending_amount > 0)
        folios_to_invoice = paid_folios
        # If the folio is unpaid we will auto invoice only the
        # not cancelled lines
        for folio in unpaid_folios:
            if any([res.state != "cancel" for res in folio.reservation_ids]):
                folios_to_invoice += folio
            else:
                folio.sudo().message_post(
                    body=self.env._(
                        "Not invoiced due to pending amounts and cancelled reservations"
                    )
                )
        for folio in folios_to_invoice:
            if with_delay:
                self.with_delay().autoinvoice_folio(folio, delay_post=True)
            else:
                # Isolate failures per folio: a single folio that cannot be
                # invoiced (e.g. simplified invoice over the limit without
                # enough fiscal data) must not abort the whole cron run.
                try:
                    self.autoinvoice_folio(folio)
                except Exception as e:
                    _logger.warning("Autoinvoicing skipped folio %s: %s", folio.name, e)
        # 2- Validate draft invoices ready for posting. Invoices created
        # in step 1 schedule their own posting job from inside
        # autoinvoice_folio; this search catches orphan drafts left over
        # from previous runs or created manually outside the cron flow.
        draft_invoices_to_post = self.env["account.move"].search(
            [
                ("state", "=", "draft"),
                (
                    "invoice_line_ids.folio_line_ids.autoinvoice_date",
                    "=",
                    date_reference,
                ),
                ("folio_ids", "!=", False),
                ("amount_total", ">", 0),
            ]
        )
        # Skip invoices that still have lines with future autoinvoice dates
        draft_invoices_to_post = draft_invoices_to_post.filtered(
            lambda inv: not inv.invoice_line_ids.folio_line_ids.filtered(
                lambda fl: fl.autoinvoice_date and fl.autoinvoice_date > date_reference
            )
        )
        for invoice in draft_invoices_to_post:
            if with_delay:
                self.with_delay().autovalidate_folio_invoice(invoice)
            else:
                # Isolate failures per invoice so one draft that cannot be
                # posted does not abort posting of the remaining drafts.
                try:
                    self.autovalidate_folio_invoice(invoice)
                except Exception as e:
                    _logger.warning(
                        "Autovalidate skipped invoice %s: %s", invoice.name, e
                    )

        if not with_delay:
            # 3- Reverse the downpayment invoices not included in final invoice
            downpayments_invoices_to_reverse = self.env["account.move.line"].search(
                [
                    ("move_id.state", "=", "posted"),
                    ("folio_line_ids.is_downpayment", "=", True),
                    ("folio_line_ids.qty_invoiced", ">", 0),
                    ("folio_ids", "in", folios.ids),
                ]
            )
            downpayment_invoices = downpayments_invoices_to_reverse.mapped("move_id")
            for downpayment_invoice in downpayment_invoices:
                downpayment_invoice._reverse_downpayment_invoices()
                downpayment_invoice.message_post(
                    body=self.env._(
                        "The downpayment invoice has been reversed "
                        "because it was not included in the "
                        "final invoice"
                    )
                )

        return True

    @api.model
    def clean_date_on_past_draft_invoices(self, date_reference):
        """
        This method is used to clean the date on past draft invoices
        """
        journal_ids = (
            self.env["account.journal"]
            .search(
                [
                    ("type", "=", "sale"),
                    ("pms_property_ids", "!=", False),
                ]
            )
            .ids
        )
        draft_invoices = self.env["account.move"].search(
            [
                ("state", "=", "draft"),
                ("invoice_date", "<", date_reference),
                ("journal_id", "in", journal_ids),
            ]
        )
        if draft_invoices:
            draft_invoices.write({"invoice_date": date_reference})
        return True

    def autovalidate_folio_invoice(self, invoice):
        try:
            with self.env.cr.savepoint():
                invoice.action_post()
                # Reverse simplified downpayment invoices
                for folio in invoice.folio_ids:
                    downpayments = folio.sale_line_ids.filtered(
                        lambda r: r.is_downpayment and r.qty_invoiced > 0
                    )
                    dp_invoices = (
                        downpayments.invoice_lines.mapped("move_id")
                    ).filtered(lambda i: i.is_simplified_invoice)
                    dp_invoices._reverse_downpayment_invoices()
        except Exception as e:
            raise ValidationError(
                self.env._("Error in autovalidate invoice: %s", str(e))
            ) from e

    def _try_populate_fiscal_data_from_id_numbers(self, partners):
        for partner in partners:
            mappable_id_numbers = partner.id_numbers.filtered(
                lambda idn: idn.category_id.partner_map_field and idn.name
            )
            for id_number in mappable_id_numbers:
                id_number.set_partner_id_field()

    def _autoinvoice_deduct_downpayments(
        self, invoices, downpayments, switched_partners
    ):
        """Deduct each down payment of the folio from at most one of the invoices.

        A down payment goes to the largest invoice of its own customer, as long
        as that invoice does not end up negative. Adding it to every invoice of
        the customer, as this used to do, deducts it twice (or fails with
        "Expected singleton") when the folio is split in two invoices for the
        same customer.

        It is not deducted anywhere, and is left to the final invoice to
        settle (pms_downpayment_lifecycle rectifies and transfers it when that
        invoice is posted), when:

        - the lines of its customer were moved to a named host because the
          simplified invoice went over the limit: the host's invoice bills
          the stay the down payment paid for;
        - it does not fit in any invoice of its customer without leaving it
          negative, e.g. the stay was already invoiced by hand and only some
          extras are left.

        Returns the down payments of the second kind, the ones a person has
        to look at.
        """
        not_fitting = self.env["folio.sale.line"]
        for downpayment in downpayments:
            partner = downpayment.default_invoice_to
            if partner in switched_partners:
                continue
            candidates = invoices.filtered(lambda inv, p=partner: inv.partner_id == p)
            if not candidates:
                continue
            for invoice in candidates.sorted("amount_total", reverse=True):
                vals = downpayment._prepare_invoice_line(
                    sequence=max(invoice.invoice_line_ids.mapped("sequence")) + 1,
                    # pms maps the taxes through the invoice fiscal position
                    # and has no default for it.
                    invoice_fpos=invoice.fiscal_position_id,
                )
                invoice.write({"invoice_line_ids": [(0, 0, vals)]})
                if invoice.currency_id.compare_amounts(invoice.amount_total, 0.0) >= 0:
                    break
                # It would leave the invoice negative: take it back out.
                deduction = invoice.invoice_line_ids.filtered(
                    lambda line, d=downpayment: d in line.folio_line_ids
                )
                invoice.write(
                    {"invoice_line_ids": [(2, line.id) for line in deduction]}
                )
            else:
                not_fitting |= downpayment
        return not_fitting

    def autoinvoice_folio(self, folio, delay_post=False):
        try:
            with self.env.cr.savepoint():
                # REVIEW: folio sale line "_compute_auotinvoice_date" sometimes
                # dont work in services (probably cache issue¿?),
                # we ensure that the date is set or recompute this
                for line in folio.sale_line_ids.filtered(
                    lambda r: not r.autoinvoice_date
                ):
                    line._compute_autoinvoice_date()
                invoices = folio.with_context(autoinvoice=True)._create_invoices(
                    grouped=True,
                    final=False,
                )
                # Safety net: abort if a folio sale line with a future
                # autoinvoice_date leaked into the draft. The autoinvoice
                # filter is meant to exclude these, but recomputations
                # triggered during _create_invoices have been observed
                # to let some through; rolling back protects against
                # early invoicing of reservations still in the future.
                today = fields.Date.today()
                for invoice in invoices:
                    leaked = invoice.invoice_line_ids.folio_line_ids.filtered(
                        lambda fl, t=today: fl.autoinvoice_date
                        and fl.autoinvoice_date > t
                    )
                    if leaked:
                        folio.sudo().message_post(
                            body=self.env._(
                                "Autoinvoice aborted: folio sale lines "
                                "with a future autoinvoice_date leaked "
                                "into the draft invoice (%s).",
                                ", ".join(leaked.mapped("name")),
                            )
                        )
                        raise ValidationError(
                            self.env._(
                                "Future folio sale lines leaked into "
                                "automatic invoice for folio %s",
                                folio.name,
                            )
                        )
                downpayments = folio.sale_line_ids.filtered(
                    lambda r: r.is_downpayment and r.qty_invoiced > 0
                )
                # Move every simplified invoice over the limit to a host with
                # full fiscal data before deducting any down payment, so that
                # the deduction knows which customers were moved away.
                switched_partners = self.env["res.partner"]
                for invoice in invoices:
                    if (
                        invoice.amount_total
                        > invoice.pms_property_id.max_amount_simplified_invoice
                        and invoice.journal_id.is_simplified_invoice
                    ):
                        all_invoice_partners = invoice.folio_ids.partner_invoice_ids
                        hosts_to_invoice = all_invoice_partners.filtered(
                            lambda p: p._check_enought_invoice_data()
                        ).mapped("id")
                        if not hosts_to_invoice:
                            self._try_populate_fiscal_data_from_id_numbers(
                                all_invoice_partners
                            )
                            hosts_to_invoice = all_invoice_partners.filtered(
                                lambda p: p._check_enought_invoice_data()
                            ).mapped("id")
                        if hosts_to_invoice:
                            switched_partners |= invoice.partner_id
                            invoice.partner_id = hosts_to_invoice[0]
                            invoice.journal_id = (
                                invoice.pms_property_id.journal_normal_invoice_id
                            )
                        else:
                            mens = self.env._(
                                "The total amount of the simplified invoice is "
                                "higher than the maximum amount allowed for "
                                "simplified invoices, and dont have enought data"
                                " in hosts to create a normal invoice."
                            )
                            folio.sudo().message_post(body=mens)
                            raise ValidationError(mens)
                not_fitting = self._autoinvoice_deduct_downpayments(
                    invoices, downpayments, switched_partners
                )
                if not_fitting:
                    folio.sudo().message_post(
                        body=self.env._(
                            "Down payments not deducted in the automatic invoice, "
                            "because they are larger than what it bills: %s. "
                            "They are left for review.",
                            ", ".join(
                                not_fitting.invoice_lines.move_id.filtered(
                                    lambda m: m.move_type == "out_invoice"
                                ).mapped("name")
                            ),
                        )
                    )
                for invoice in invoices:
                    if delay_post:
                        eta = datetime.now() + timedelta(minutes=15)
                        self.with_delay(eta=eta).autovalidate_folio_invoice(invoice)
                    else:
                        invoice.action_post()
                if not delay_post:
                    # The downpayment invoices that not was included in final
                    # invoice, are reversed
                    downpayment_invoices = (
                        downpayments.filtered(
                            lambda d: d.qty_invoiced > 0
                        ).invoice_lines.mapped("move_id")
                    ).filtered(lambda i: i.is_simplified_invoice)
                    downpayment_invoices._reverse_downpayment_invoices()
        except Exception as e:
            raise ValidationError(
                self.env._("Error in autoinvoicing folio: %s", str(e))
            ) from e
