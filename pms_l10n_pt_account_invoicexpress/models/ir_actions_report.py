import io
from collections import OrderedDict

from odoo import models


class IrActionsReport(models.Model):
    _inherit = "ir.actions.report"

    def _render_qweb_pdf_prepare_streams(self, report_ref, data, res_ids=None):
        """Certified invoices print the PDF of InvoiceXpress, never Odoo's.

        Download, PDF of several invoices, e-mail and portal all go through
        here. The invoices that are not certified are rendered as usual and
        every PDF keeps its place in the print.
        """
        if not res_ids or not self._is_invoice_report(report_ref):
            return super()._render_qweb_pdf_prepare_streams(
                report_ref, data, res_ids=res_ids
            )
        invoices = self.env["account.move"].browse(res_ids)
        certified = invoices.filtered("invoicexpress_id")
        if not certified:
            return super()._render_qweb_pdf_prepare_streams(
                report_ref, data, res_ids=res_ids
            )
        others = [res_id for res_id in res_ids if res_id not in certified.ids]
        other_streams = (
            super()._render_qweb_pdf_prepare_streams(report_ref, data, res_ids=others)
            if others
            else {}
        )
        attachments = certified._pms_ix_pdf_attachments()
        collected_streams = OrderedDict()
        for invoice in invoices:
            if invoice.id in collected_streams:
                continue
            if invoice in certified:
                attachment = attachments[invoice.id]
                collected_streams[invoice.id] = {
                    "stream": io.BytesIO(attachment.raw),
                    "attachment": attachment,
                }
            elif invoice.id in other_streams:
                collected_streams[invoice.id] = other_streams[invoice.id]
        if False in other_streams:
            # Odoo could not split its own PDF per invoice: it goes last.
            collected_streams[False] = other_streams[False]
        return collected_streams
