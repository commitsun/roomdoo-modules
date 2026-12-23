import logging
from datetime import datetime

import pytz
import werkzeug.exceptions

from odoo import _, fields
from odoo.exceptions import MissingError, UserError, ValidationError
from odoo.osv import expression
from odoo.tools import get_lang

from odoo.addons.base_rest import restapi
from odoo.addons.base_rest_datamodel.restapi import Datamodel
from odoo.addons.component.core import Component

from ..pms_api_rest_utils import (
    pms_api_check_access,
    pms_api_check_property,
    pms_api_property_domain,
)

_logger = logging.getLogger(__name__)


class PmsTransactionService(Component):
    _inherit = "base.rest.service"
    _name = "pms.transaction.service"
    _usage = "transactions"
    _collection = "pms.services"

    @restapi.method(
        [
            (
                [
                    "/",
                ],
                "GET",
            )
        ],
        input_param=Datamodel("pms.transaction.search.param", is_list=False),
        output_param=Datamodel("pms.transaction.results", is_list=False),
        auth="jwt_api_pms",
    )
    def get_transactions(self, pms_transactions_search_param):
        limits = self.env["pms.api.listing.limits"]
        limits.check_page_size(pms_transactions_search_param.limit)
        order_by_param = False
        result_transactions = []
        # The payments of the user's companies and properties only (or without
        # a property), whatever journal or property is asked: a journal can be
        # shared by several properties, and pmsPropertyId may come as 0.
        domain_fields = [
            ("state", "=", "posted"),
            ("company_id", "in", self.env.user.company_ids.ids),
        ] + pms_api_property_domain(self.env.user)
        # Checked before anything is searched or counted with them.
        pms_api_check_property(
            self.env.user, pms_transactions_search_param.pmsPropertyId
        )
        if pms_transactions_search_param.transactionMethodId:
            pms_api_check_access(
                user=self.env.user,
                records=self.env["account.journal"]
                .sudo()
                .browse(pms_transactions_search_param.transactionMethodId)
                .exists(),
            )
            domain_fields.append(
                ("journal_id", "=", pms_transactions_search_param.transactionMethodId),
            )
        elif pms_transactions_search_param.pmsPropertyId:
            pms_property = (
                self.env["pms.property"]
                .sudo()
                .browse(pms_transactions_search_param.pmsPropertyId)
            )
            pms_api_check_access(user=self.env.user, records=pms_property)
            available_journals = pms_property._get_payment_methods(
                automatic_included=True
            ).journal_id.sudo()
            # REVIEW: avoid send to app generic company journals
            available_journals = available_journals.filtered(
                lambda j: j.pms_property_ids
            )
            domain_fields.append(("journal_id", "in", available_journals.ids))
        domain_filter = list()
        if pms_transactions_search_param.filter:
            # TODO: filter by folio and invoice
            for search in pms_transactions_search_param.filter.split(" "):
                subdomains = [
                    [("name", "ilike", search)],
                    [("ref", "ilike", search)],
                    [("payment_reference", "ilike", search)],
                    [("partner_id.display_name", "ilike", search)],
                ]
                domain_filter.append(expression.OR(subdomains))

        if (
            pms_transactions_search_param.dateStart
            and pms_transactions_search_param.dateEnd
        ):
            date_from = fields.Date.from_string(pms_transactions_search_param.dateStart)
            date_to = fields.Date.from_string(pms_transactions_search_param.dateEnd)
            domain_fields.extend(
                [
                    ("date", ">=", date_from),
                    ("date", "<=", date_to),
                ]
            )

        if pms_transactions_search_param.transactionType:
            transaction_types = pms_transactions_search_param.transactionType.split(",")
            type_domain = []

            for transaction_type in transaction_types:
                payment_type, partner_type = self._get_mapper_transaction_type(
                    transaction_type
                )
                type_domain.append(
                    [
                        ["partner_type", "=", partner_type],
                        ["payment_type", "=", payment_type],
                    ]
                )

            if type_domain:
                type_domain = expression.OR(type_domain)
                domain_fields.extend(type_domain)
        if domain_filter:
            domain = expression.AND([domain_fields, domain_filter[0]])
        else:
            domain = domain_fields
        PmsTransactionResults = self.env.datamodels["pms.transaction.results"]
        PmsTransactiontInfo = self.env.datamodels["pms.transaction.info"]
        total_transactions = self.env["account.payment"].sudo().search_count(domain)
        group_transactions = (
            self.env["account.payment"]
            .sudo()
            .read_group(domain=domain, fields=["amount:sum"], groupby=["payment_type"])
        )
        amount_result = 0
        if group_transactions:
            total_inbound = next(
                (
                    item["amount"]
                    for item in group_transactions
                    if item["payment_type"] == "inbound"
                ),
                0,
            )
            total_outbound = next(
                (
                    item["amount"]
                    for item in group_transactions
                    if item["payment_type"] == "outbound"
                ),
                0,
            )
            amount_result = total_inbound - total_outbound
        if pms_transactions_search_param.orderBy:
            order_by_param = self._get_mapped_order_by_field(
                pms_transactions_search_param.orderBy
            ) + (" desc" if pms_transactions_search_param.orderDesc else " asc")
        if not pms_transactions_search_param.limit:
            limits.check_unpaged_count(
                self.env["account.payment"].sudo().search_count(domain),
                pms_transactions_search_param.limit,
            )
        transactions = (
            self.env["account.payment"]
            .sudo()
            .search(
                domain,
                order=order_by_param if order_by_param else False,
                limit=pms_transactions_search_param.limit,
                offset=pms_transactions_search_param.offset,
            )
        )
        pms_api_check_access(user=self.env.user, records=transactions)
        for transaction in transactions:
            destination_journal_id = False
            if transaction.is_internal_transfer:
                if (
                    transaction.payment_type == "inbound"
                    and transaction.pms_api_counterpart_payment_id.id
                    in transactions.ids
                ):
                    continue
                outbound_transaction = (
                    transaction
                    if transaction.payment_type == "outbound"
                    else transaction.pms_api_counterpart_payment_id
                )
                inbound_transaction = (
                    transaction
                    if transaction.payment_type == "inbound"
                    else transaction.pms_api_counterpart_payment_id
                )
                transaction = (
                    outbound_transaction
                    if outbound_transaction
                    else inbound_transaction
                )
                if inbound_transaction:
                    destination_journal_id = inbound_transaction.journal_id.id
            downpayment_invoice = next(
                (
                    inv
                    for inv in transaction.reconciled_invoice_ids
                    if inv._is_downpayment()
                ),
                None,
            )
            result_transactions.append(
                PmsTransactiontInfo(
                    id=transaction.id,
                    name=transaction.name if transaction.name else None,
                    amount=round(
                        transaction.amount_company_currency_signed
                        if transaction.is_internal_transfer
                        else transaction.amount,
                        2,
                    ),
                    journalId=transaction.journal_id.id
                    if transaction.journal_id
                    else None,
                    destinationJournalId=destination_journal_id or None,
                    date=datetime.combine(
                        transaction.date, datetime.min.time()
                    ).isoformat(),
                    partnerId=transaction.partner_id.id
                    if transaction.partner_id
                    else None,
                    partnerName=transaction.partner_id.name
                    if transaction.partner_id
                    else None,
                    reference=transaction.ref if transaction.ref else None,
                    paymentReference=transaction.payment_reference or "",
                    createUid=transaction.create_uid
                    if transaction.create_uid
                    else None,
                    transactionType=transaction.pms_api_transaction_type or None,
                    isReconcilied=transaction.is_matched,
                    downPaymentInvoiceId=downpayment_invoice.id
                    if downpayment_invoice
                    else None,
                )
            )
        return PmsTransactionResults(
            transactions=result_transactions,
            total=round(amount_result, 2),
            totalTransactions=total_transactions,
        )

    @restapi.method(
        [
            (
                [
                    "/<int:transaction_id>",
                ],
                "GET",
            )
        ],
        output_param=Datamodel("pms.transaction.info", is_list=False),
        auth="jwt_api_pms",
    )
    def get_transaction(self, transaction_id):
        PmsTransactiontInfo = self.env.datamodels["pms.transaction.info"]
        transaction = self.env["account.payment"].sudo().browse(transaction_id)
        if not transaction.exists():
            raise MissingError(_("Transaction not found"))
        pms_api_check_access(user=self.env.user, records=transaction)
        destination_journal_id = False
        if transaction.is_internal_transfer:
            destination_journal_id = (
                transaction.pms_api_counterpart_payment_id.journal_id.id
            )
        downpayment_invoice = next(
            (
                inv
                for inv in transaction.reconciled_invoice_ids
                if inv._is_downpayment()
            ),
            None,
        )
        return PmsTransactiontInfo(
            id=transaction.id,
            name=transaction.name if transaction.name else None,
            amount=transaction.amount,
            journalId=transaction.journal_id.id if transaction.journal_id else None,
            destinationJournalId=destination_journal_id or None,
            date=datetime.combine(transaction.date, datetime.min.time()).isoformat(),
            partnerId=transaction.partner_id.id if transaction.partner_id else None,
            partnerName=transaction.partner_id.name if transaction.partner_id else None,
            reference=transaction.ref if transaction.ref else None,
            paymentReference=transaction.payment_reference or "",
            createUid=transaction.create_uid.id if transaction.create_uid else None,
            transactionType=transaction.pms_api_transaction_type or None,
            isReconcilied=transaction.is_matched,
            downPaymentInvoiceId=downpayment_invoice.id
            if downpayment_invoice
            else None,
        )

    @restapi.method(
        [
            (
                [
                    "/",
                ],
                "POST",
            )
        ],
        input_param=Datamodel("pms.transaction.info", is_list=False),
        auth="jwt_api_pms",
    )
    def create_transaction(self, pms_transaction_info):
        pay_date = fields.Date.from_string(pms_transaction_info.date)
        payment_type, partner_type = self._get_mapper_transaction_type(
            pms_transaction_info.transactionType
        )
        journal = (
            self.env["account.journal"].sudo().browse(pms_transaction_info.journalId)
        )
        if not journal.exists():
            raise MissingError(_("Journal not found"))
        pms_api_check_access(user=self.env.user, records=journal)
        is_internal_transfer = (
            pms_transaction_info.transactionType == "internal_transfer"
        )
        partner_id = (
            pms_transaction_info.partnerId
            if pms_transaction_info.transactionType != "internal_transfer"
            else journal.company_id.partner_id.id
        )
        vals = {
            "amount": pms_transaction_info.amount,
            "journal_id": pms_transaction_info.journalId,
            "date": pay_date,
            "partner_id": partner_id,
            "ref": pms_transaction_info.reference,
            "state": "draft",
            "payment_type": payment_type,
            "partner_type": partner_type,
            "is_internal_transfer": is_internal_transfer,
        }
        if is_internal_transfer:
            destination_journal = (
                self.env["account.journal"]
                .sudo()
                .browse(pms_transaction_info.destinationJournalId)
            )
            if not destination_journal.exists():
                raise MissingError(_("Journal not found"))
            # The money cannot be sent to a journal of another property.
            pms_api_check_access(user=self.env.user, records=destination_journal)
            vals["destination_journal_id"] = pms_transaction_info.destinationJournalId
            vals["partner_bank_id"] = (
                self.env["account.journal"]
                .sudo()
                .browse(pms_transaction_info.destinationJournalId)
                .bank_account_id.id
            )
        pay = self.env["account.payment"].sudo().create(vals)
        if journal.type == "cash":
            # REVIEW: Temporaly, if not cash session open,
            # create a new one automatically
            # Review this in pms_folio_service (/charge & /refund)
            # and in pms_transaction_service (POST)
            last_session = self._get_last_cash_session(journal_id=journal.id)
            if not last_session or last_session.is_complete:
                self._action_open_cash_session(
                    pms_property_id=journal.pms_property_ids[0].id
                    if journal.pms_property_ids
                    else False,
                    amount=last_session.balance_end_real,
                    journal_id=journal.id,
                    force=False,
                )
        pay.action_post()
        if is_internal_transfer:
            destination_journal = (
                self.env["account.journal"]
                .sudo()
                .browse(pms_transaction_info.destinationJournalId)
            )
            if destination_journal.type == "cash":
                # REVIEW: Temporaly, if not cash session open,
                # create a new one automatically
                # Review this in pms_folio_service (/charge & /refund)
                # and in pms_transaction_service (POST)
                last_session = self._get_last_cash_session(journal_id=journal.id)
                if not last_session or last_session.is_complete:
                    self._action_open_cash_session(
                        pms_property_id=journal.pms_property_ids[0].id
                        if journal.pms_property_ids
                        else False,
                        amount=last_session.balance_end_real,
                        journal_id=pms_transaction_info.destinationJournalId,
                        force=False,
                    )
        return pay.id

    @restapi.method(
        [
            (
                [
                    "/p/<int:transaction_id>",
                ],
                "PATCH",
            )
        ],
        input_param=Datamodel("pms.transaction.info", is_list=False),
        auth="jwt_api_pms",
    )
    # flake8: noqa: C901
    def update_transaction(self, transaction_id, pms_transaction_info):
        transaction = self.env["account.payment"].sudo().browse(transaction_id)
        if not transaction.exists():
            raise MissingError(_("Transaction not found"))
        pms_api_check_access(user=self.env.user, records=transaction)
        # A payment settled against a bank statement cannot be modified: every
        # path below resets it to draft, which would break that settlement.
        # Internal transfers move both legs together, so the counterpart counts
        # as well. The FastAPI service already refuses this; without it here the
        # same payment is blocked on one screen and editable on the other.
        legs = transaction + transaction.paired_internal_transfer_payment_id
        if any(legs.mapped("is_matched")):
            raise UserError(
                _(
                    "This payment is reconciled against a bank statement and "
                    "cannot be modified."
                )
            )
        vals = {}
        # TODO: Downpayment invoiced (search invoice, reverse it and create a new one)
        # Get generic update vals
        if pms_transaction_info.amount is not None and round(
            pms_transaction_info.amount, 2
        ) != round(transaction.amount, 2):
            vals["amount"] = pms_transaction_info.amount
        # Review: review all input parameters in all services
        # to determine the handling of values: False or 0, None, and empty string ''
        if (
            pms_transaction_info.partnerId
            and pms_transaction_info.partnerId != transaction.partner_id.id
        ):
            vals["partner_id"] = pms_transaction_info.partnerId
        if (
            pms_transaction_info.reference is not None
            and pms_transaction_info.reference != transaction.ref
        ):
            vals["ref"] = pms_transaction_info.reference
        if pms_transaction_info.date and pms_transaction_info.date != transaction.date:
            vals["date"] = fields.Date.from_string(pms_transaction_info.date)
        if (
            pms_transaction_info.journalId
            and pms_transaction_info.journalId != transaction.journal_id.id
        ):
            new_journal = (
                self.env["account.journal"]
                .sudo()
                .browse(pms_transaction_info.journalId)
            )
            if not new_journal.exists():
                raise MissingError(_("Journal not found"))
            pms_api_check_access(user=self.env.user, records=new_journal)
            if new_journal.type == "cash":
                last_cash_session = self._get_last_cash_session(new_journal.id)
                new_date = vals.get("date", transaction.date)
                if new_date < last_cash_session.create_date.date():
                    raise UserError(
                        _(
                            "You cannot create a cash payment for a date "
                            "before the last cash session"
                        )
                    )
            transaction.action_draft()
            transaction.action_cancel()
            vals["journal_id"] = new_journal.id
            transaction = transaction.copy()
        if vals:
            transaction.action_draft()
            transaction.write(vals)
            transaction.action_post()
        return transaction.id

    @restapi.method(
        [
            (
                [
                    "/cash-register",
                ],
                "GET",
            )
        ],
        input_param=Datamodel("pms.cash.register.search.param", is_list=False),
        output_param=Datamodel("pms.cash.register.info", is_list=False),
        auth="jwt_api_pms",
    )
    def get_cash_register(self, cash_register_search_param):
        self._check_cash_journal(cash_register_search_param.journalId)
        statement = self._get_last_cash_session(
            journal_id=cash_register_search_param.journalId,
        )
        CashRegister = self.env.datamodels["pms.cash.register.info"]
        if not statement:
            return CashRegister(
                state="close",
                userId=1,
                balance=0,
                dateTime=fields.Datetime.now().isoformat(),
            )
        isOpen = self._is_cash_session_open(statement)
        timezone = pytz.timezone(self.env.context.get("tz") or "UTC")
        create_date_utc = pytz.UTC.localize(statement.create_date)
        create_date = create_date_utc.astimezone(timezone)
        date_done = False
        if statement.is_complete:
            date_done_utc = pytz.UTC.localize(statement.write_date)
            date_done = date_done_utc.astimezone(timezone)

        return CashRegister(
            state="open" if isOpen else "close",
            userId=statement.create_uid.id,
            balance=self.get_balance_start(statement)
            if isOpen
            else statement.balance_end,
            dateTime=create_date.isoformat()
            if isOpen
            else date_done.isoformat()
            if date_done
            else None,
        )

    @restapi.method(
        [
            (
                [
                    "/cash-register",
                ],
                "POST",
            )
        ],
        input_param=Datamodel("pms.cash.register.action", is_list=False),
        output_param=Datamodel("pms.cash.register.result", is_list=False),
        auth="jwt_api_pms",
    )
    def cash_register(self, cash_register_action):
        PmsCashRegisterResult = self.env.datamodels["pms.cash.register.result"]
        # Both come from the caller and a session is created with them.
        pms_api_check_property(self.env.user, cash_register_action.pmsPropertyId)
        self._check_cash_journal(cash_register_action.journalId)
        if cash_register_action.action == "open":
            dict_result = self._action_open_cash_session(
                pms_property_id=cash_register_action.pmsPropertyId,
                amount=cash_register_action.amount,
                journal_id=cash_register_action.journalId,
                force=cash_register_action.forceAction,
            )
        elif cash_register_action.action == "close":
            dict_result = self._action_close_cash_session(
                pms_property_id=cash_register_action.pmsPropertyId,
                amount=cash_register_action.amount,
                journal_id=cash_register_action.journalId,
                force=cash_register_action.forceAction,
            )
        else:
            raise ValidationError(
                _("No action cash register found (only allowed open/close actions")
            )
        return PmsCashRegisterResult(
            result=dict_result["result"],
            diff=dict_result["diff"],
        )

    def _check_cash_journal(self, journal_id):
        """Refuse a cash journal that only other properties use."""
        pms_api_check_access(
            user=self.env.user,
            records=self.env["account.journal"].sudo().browse(journal_id).exists(),
        )

    def _action_open_cash_session(self, pms_property_id, amount, journal_id, force):
        last_statement = self._get_last_cash_session(
            journal_id=journal_id,
            pms_property_id=pms_property_id,
        )
        # If a cash session is already open, do not create a duplicate one: a
        # second open statement would steal the day's payments and lead to a
        # double count of those payments when closing. Just reuse the open one.
        if last_statement and self._is_cash_session_open(last_statement):
            return {"result": True, "diff": 0}
        compute_end_balance = (
            round(last_statement.balance_end_real, 2) if last_statement else 0
        )
        if round(compute_end_balance, 2) == round(amount, 2) or force:
            diff = round(amount - compute_end_balance, 2)
            statement = (
                self.env["account.bank.statement"]
                .sudo()
                .create(
                    {
                        "name": datetime.today().strftime(
                            get_lang(self.env).date_format
                        )
                        + " ("
                        + self.env.user.login
                        + ")",
                        "journal_id": journal_id,
                        "pms_property_id": pms_property_id,
                    }
                )
            )
            if diff != 0 and force:
                # Create lost/profit line
                self._post_statement_difference(
                    amount=diff,
                    statement_id=statement.id,
                    journal_id=journal_id,
                )
            return {"result": True, "diff": diff}
        else:
            diff = round(amount - last_statement.balance_end, 2)
            return {"result": False, "diff": diff}

    def _action_close_cash_session(self, pms_property_id, amount, journal_id, force):
        statement = self._get_last_cash_session(
            journal_id=journal_id,
            pms_property_id=pms_property_id,
        )
        if not statement:
            return {"result": True, "diff": 0}
        # Serialize concurrent close requests on the same session (e.g. a
        # double click on the front close button): the second request waits
        # on the row lock until the first one commits, and then sees the
        # session already closed instead of pouring the payments again.
        self.env.cr.execute(
            "SELECT id FROM account_bank_statement WHERE id = %s FOR UPDATE",
            (statement.id,),
        )
        statement.invalidate_recordset()
        # Only the explicit flag here: the is_complete fallback of
        # _is_cash_session_open would misread a force-opened session (whose
        # difference line makes it compute complete) as closed and skip
        # pouring its payments.
        if "cash_session_closed" in statement._fields and statement.cash_session_closed:
            return {"result": True, "diff": 0}
        session_payments = (
            self.env["account.payment"]
            .sudo()
            .search(
                [
                    ("journal_id", "=", journal_id),
                    ("pms_property_id", "=", pms_property_id),
                    ("state", "=", "posted"),
                    ("create_date", ">=", statement.create_date),
                ]
            )
        )
        # A payment already matched against a statement line was poured by a
        # previous close request: pouring it again would duplicate the line.
        session_payments = session_payments.filtered(lambda p: not p.is_matched)
        if statement.line_ids and not session_payments:
            # Repeated close request: the session lines were already created.
            self._mark_cash_session_closed(statement)
            return {"result": True, "diff": 0}
        session_payments_amount = sum(
            session_payments.filtered(lambda x: x.payment_type == "inbound").mapped(
                "amount"
            )
        ) - sum(
            session_payments.filtered(lambda x: x.payment_type == "outbound").mapped(
                "amount"
            )
        )

        compute_end_balance = round(
            self.get_balance_start(statement) + session_payments_amount, 2
        )
        if round(compute_end_balance, 2) == round(amount, 2):
            if not session_payments:
                statement.unlink()
                return {
                    "result": True,
                    "diff": 0,
                }
            self._session_create_statement_lines(
                session_payments, statement, amount, auto_conciliation=True
            )
            # Force to complete the statement
            statement._compute_balance_start()
            self._mark_cash_session_closed(statement)
            return {
                "result": True,
                "diff": 0,
            }
        elif force:
            # Create lost/profit line
            diff = round(amount - compute_end_balance, 2)
            self._post_statement_difference(
                amount=diff,
                statement_id=statement.id,
                journal_id=journal_id,
            )
            self._session_create_statement_lines(
                session_payments, statement, amount, auto_conciliation=True
            )
            # Force to complete the statement
            statement._compute_balance_start()
            self._mark_cash_session_closed(statement)
            return {
                "result": True,
                "diff": diff,
            }
        else:
            diff = round(amount - compute_end_balance, 2)
            return {
                "result": False,
                "diff": diff,
            }

    @restapi.method(
        [
            (
                [
                    "/transactions-report",
                ],
                "GET",
            )
        ],
        input_param=Datamodel("pms.report.search.param", is_list=False),
        output_param=Datamodel("pms.report", is_list=False),
        auth="jwt_api_pms",
    )
    def transactions_report(self, pms_transaction_report_search_param):
        pms_property_id = pms_transaction_report_search_param.pmsPropertyId
        pms_property = self.env["pms.property"].sudo().browse(pms_property_id)
        if not pms_property.exists():
            raise MissingError(_("Property not found"))
        pms_api_check_access(user=self.env.user, records=pms_property)
        date_from = fields.Date.from_string(
            pms_transaction_report_search_param.dateFrom
        )
        date_to = fields.Date.from_string(pms_transaction_report_search_param.dateTo)

        report_wizard = (
            self.env["cash.daily.report.wizard"]
            .sudo()
            .create(
                {
                    "date_start": date_from,
                    "date_end": date_to,
                    "pms_property_id": pms_property_id,
                }
            )
        )
        result = report_wizard._export(pms_property_id)
        file_name = result["xls_filename"]
        base64EncodedStr = result["xls_binary"]
        PmsResponse = self.env.datamodels["pms.report"]
        return PmsResponse(fileName=file_name, binary=base64EncodedStr)

    def _get_mapper_transaction_type(self, transaction_type):
        if transaction_type == "internal_transfer":
            return "outbound", "customer"
        elif transaction_type == "customer_inbound":
            return "inbound", "customer"
        elif transaction_type == "customer_outbound":
            return "outbound", "customer"
        elif transaction_type == "supplier_inbound":
            return "inbound", "supplier"
        elif transaction_type == "supplier_outbound":
            return "outbound", "supplier"

    def _session_create_statement_lines(
        self, session_payments, statement, amount, auto_conciliation
    ):
        payment_statement_line_match_dict = []
        for record in session_payments:
            journal = record.journal_id
            vals = {
                "date": record.date,
                "journal_id": journal.id,
                "amount": record.amount
                if record.payment_type == "inbound"
                else -record.amount,
                "payment_ref": " · ".join(
                    filter(None, [record.ref, record.payment_reference])
                )
                if record.payment_reference
                else record.ref,
                "partner_id": record.partner_id.id,
                "pms_property_id": record.pms_property_id.id,
                "statement_id": statement.id,
            }
            statement_line = self.env["account.bank.statement.line"].sudo().create(vals)
            payment_statement_line_match_dict.append(
                {
                    "payment_id": record.id,
                    "statement_line_id": statement_line.id,
                }
            )

        # Not call to button post to avoid create profit/loss line
        # (_check_balance_end_real_same_as_computed)
        if not statement.name:
            statement._set_next_sequence()
        statement.balance_end = amount
        lines_of_moves_to_post = statement.line_ids.filtered(
            lambda line: line.move_id.state != "posted"
        )
        if lines_of_moves_to_post:
            lines_of_moves_to_post.move_id._post(soft=False)

        if auto_conciliation:
            for match in payment_statement_line_match_dict:
                payment = self.env["account.payment"].sudo().browse(match["payment_id"])
                statement_line = (
                    self.env["account.bank.statement.line"]
                    .sudo()
                    .browse(match["statement_line_id"])
                )
                pay = payment
                payment_move_line = payment.move_id.line_ids.filtered(
                    lambda x, p=pay: x.reconciled is False
                    and x.journal_id == journal
                    and x.account_id in p._get_valid_liquidity_accounts()
                )
                statement_line_move = statement_line.move_id
                statement_move_line = statement_line_move.line_ids.filtered(
                    lambda line: line.account_id.reconcile
                    or line.account_id == line.journal_id.suspense_account_id
                )
                if payment_move_line and statement_move_line:
                    statement_move_line.account_id = payment_move_line.account_id
                    lines_to_reconcile = payment_move_line + statement_move_line
                    lines_to_reconcile.reconcile()

    def _is_cash_session_open(self, statement):
        """Whether the session is open, keyed off cash_session_closed when
        pms_fastapi is installed (see _mark_cash_session_closed). The
        is_complete fallback misreads force-opened sessions (their difference
        line makes them compute complete), so it is only a fallback.
        """
        if "cash_session_closed" in statement._fields:
            return not statement.cash_session_closed
        return not statement.is_complete

    def _mark_cash_session_closed(self, statement):
        """TEMPORARY bridge to the FastAPI cash-session state. REMOVE WITH THIS MODULE.

        ``cash_session_closed`` is owned by pms_fastapi (the surviving API),
        which keys the open/closed state off it. While both APIs coexist behind
        feature flags a cash session may be opened on one and closed on the
        other, so this legacy API must also stamp the flag — otherwise a session
        closed here would still look open to pms_fastapi.

        This is throwaway glue: pms_api_rest is legacy and will be retired. When
        it is, delete this method (and its callers) outright; nothing here needs
        to migrate, the field stays in pms_fastapi. The field only exists when
        pms_fastapi is installed (the only case where anyone reads it), so the
        write is guarded on its presence.
        """
        if "cash_session_closed" not in statement._fields:
            return
        statement.write(
            {
                "cash_session_closed": True,
                "cash_session_closed_uid": self.env.user.id,
                "cash_session_closed_date": fields.Datetime.now(),
            }
        )

    def _get_last_cash_session(self, journal_id, pms_property_id=False):
        domain = [("journal_id", "=", journal_id)]
        if pms_property_id:
            domain.append(("pms_property_id", "=", pms_property_id))
        statement = (
            self.env["account.bank.statement"]
            .sudo()
            .search(
                domain,
                # Order by create_date, not date: an open session without lines
                # has date=NULL, which sorts first (NULLS FIRST) on "date desc"
                # and would shadow a more recent, already completed session.
                order="create_date desc, id desc",
                limit=1,
            )
        )
        pms_api_check_access(user=self.env.user, records=statement)
        return statement

    def _get_mapped_order_by_field(self, field):
        if field == "name":
            result = "name"
        elif field == "date":
            result = "date"
        elif field == "reference":
            result = "ref"
        elif field == "amount":
            result = "amount"
        else:
            raise werkzeug.exceptions.MethodNotAllowed(description="Field not allowed")
        return result

    def _post_statement_difference(
        self, amount, statement_id, journal_id, is_opening=False
    ):
        if amount:
            statement = self.env["account.bank.statement"].sudo().browse(statement_id)
            st_line_vals = {
                "statement_id": statement_id,
                "journal_id": journal_id,
                "amount": amount,
                "date": fields.Date.today(),
            }
            if amount < 0.0:
                if not statement.journal_id.loss_account_id:
                    raise UserError(
                        _(
                            "Please go on the %s journal and define a"
                            " Loss Account. This account will be used"
                            " to record cash difference.",
                            statement.journal_id.name,
                        )
                    )

                st_line_vals["payment_ref"] = _(
                    "Cash difference observed during the counting (Loss)"
                ) + (_(" - opening") if is_opening else _(" - closing"))
                st_line_vals[
                    "counterpart_account_id"
                ] = statement.journal_id.loss_account_id.id
            else:
                # self.cash_register_difference  > 0.0
                if not statement.journal_id.profit_account_id:
                    raise UserError(
                        _(
                            "Please go on the %s journal and define a"
                            " Profit Account. This account will be"
                            " used to record cash difference.",
                            statement.journal_id.name,
                        )
                    )

                st_line_vals["payment_ref"] = _(
                    "Cash difference observed during the counting (Profit)"
                ) + (_(" - opening") if is_opening else _(" - closing"))
                st_line_vals[
                    "counterpart_account_id"
                ] = statement.journal_id.profit_account_id.id

            self.env["account.bank.statement.line"].sudo().create(st_line_vals)

    def get_balance_start(self, statement):
        # If not lines, the balance start is the balance start of the previous statement
        # Odoo dont compute bañance_start in statement if not lines
        if statement.line_ids:
            return statement.balance_start
        else:
            # statement lines ir order_by internal_index,
            # so the first line is the last line created
            # we use search limit=1 to get the last line created
            previous_line_with_statement = (
                self.env["account.bank.statement.line"]
                .sudo()
                .search(
                    [
                        ("journal_id", "=", statement.journal_id.id),
                        ("state", "=", "posted"),
                        ("statement_id", "!=", False),
                    ],
                    limit=1,
                )
            )
            if previous_line_with_statement:
                return previous_line_with_statement.statement_id.balance_end_real
            else:
                return 0
