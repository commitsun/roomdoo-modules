import base64
import json
import logging
from datetime import datetime, timedelta

import pytz

from odoo import _, fields
from odoo.exceptions import AccessError, MissingError, UserError, ValidationError
from odoo.osv import expression
from odoo.tools import get_lang

from odoo.addons.base_rest import restapi
from odoo.addons.base_rest_datamodel.restapi import Datamodel
from odoo.addons.component.core import Component
from odoo.addons.portal.controllers.portal import CustomerPortal

from ..pms_api_rest_utils import (
    pms_api_check_access,
    precheckin_share_url,
    url_image_pms_api_rest,
)

_logger = logging.getLogger(__name__)


def is_adult(birthdate):
    if not birthdate:
        return False
    today = datetime.now()
    age = (
        today.year
        - birthdate.year
        - ((today.month, today.day) < (birthdate.month, birthdate.day))
    )
    return age >= 18


class PmsFolioService(Component):
    _inherit = "base.rest.service"
    _name = "pms.folio.service"
    _usage = "folios"
    _collection = "pms.services"

    def _get_pms_payment_method_line(self, journal):
        """Return the preferred inbound payment method line for PMS payments."""
        lines = journal.inbound_payment_method_line_ids
        return lines.filtered("allowed_on_pms")[:1] or lines[:1]

    def get_autoinclude_loyalty_by_code(self, reservation, internal_comment=False):
        """
        This method is used to get the autoinclude loyalty by code
        """
        promos = (
            self.env["loyalty.program"]
            .sudo()
            .search(
                [
                    ("company_id", "=", reservation.company_id.id),
                ]
            )
        )
        cmds = []
        if not internal_comment:
            return cmds
        for promo in promos.filtered(
            lambda p: p.rule_ids.filtered(
                lambda r: r.code and r.code in internal_comment
            )
        ):
            reward = promo.reward_ids[0] if promo.reward_ids else False
            if not reward:
                continue
            product = reward.discount_line_product_id
            if reward.discount_mode == "percent":
                price = -reward.discount * reservation.price_room_services_set / 100
            else:
                price = -reward.discount
            if not product or price == 0:
                continue
            cmds.append(
                (
                    0,
                    False,
                    {
                        "product_id": product.id,
                        "reservation_id": reservation.id,
                        "service_line_ids": [
                            (
                                0,
                                False,
                                {
                                    "date": reservation.checkin,
                                    "price_unit": price,
                                    "day_qty": 1,
                                },
                            )
                        ],
                    },
                )
            )
        return cmds

    @restapi.method(
        [
            (
                [
                    "/<int:folio_id>",
                ],
                "GET",
            )
        ],
        output_param=Datamodel("pms.folio.info", is_list=False),
        auth="jwt_api_pms",
    )
    def get_folio(self, folio_id):
        folio = (
            self.env["pms.folio"]
            .sudo()
            .search(
                [
                    ("id", "=", folio_id),
                ]
            )
        )
        if folio:
            pms_api_check_access(user=self.env.user, records=folio)
            portal_url = (
                self.env["ir.config_parameter"].sudo().get_param("web.base.url")
                + folio.get_portal_url()
            )
            property_tz = pytz.timezone(folio.pms_property_id.tz or "UTC")
            create_date_local = pytz.UTC.localize(folio.create_date).astimezone(
                property_tz
            )
            currency_company = (
                True if folio.currency_id == folio.company_id.currency_id else False
            )
            amount_total = (
                folio.amount_total
                if currency_company
                else folio.currency_id._convert(
                    folio.amount_total,
                    folio.company_id.currency_id,
                    folio.company_id,
                    folio.create_date,
                )
            )
            pending_amount = (
                folio.pending_amount
                if currency_company
                else folio.currency_id._convert(
                    folio.pending_amount,
                    folio.company_id.currency_id,
                    folio.company_id,
                    folio.create_date,
                )
            )
            PmsFolioInfo = self.env.datamodels["pms.folio.info"]
            return PmsFolioInfo(
                id=folio.id,
                name=folio.name,
                partnerId=folio.partner_id if folio.partner_id else None,
                partnerName=folio.partner_name if folio.partner_name else None,
                partnerPhone=folio.mobile if folio.mobile else None,
                partnerEmail=folio.email if folio.email else None,
                state=folio.state,
                amountTotal=round(amount_total, 2),
                reservationType=folio.reservation_type,
                pendingAmount=round(pending_amount, 2),
                firstCheckin=str(folio.first_checkin),
                lastCheckout=str(folio.last_checkout),
                createDate=create_date_local.isoformat(),
                createdBy=folio.create_uid.name,
                internalComment=folio.internal_comment
                if folio.internal_comment
                else None,
                invoiceStatus=folio.invoice_status,
                pricelistId=folio.pricelist_id if folio.pricelist_id else None,
                saleChannelId=folio.sale_channel_origin_id
                if folio.sale_channel_origin_id
                else None,
                agencyId=folio.agency_id if folio.agency_id else None,
                externalReference=folio.external_reference
                if folio.external_reference
                else None,
                closureReasonId=folio.closure_reason_id,
                outOfServiceDescription=folio.out_service_description
                if folio.out_service_description
                else None,
                portalUrl=portal_url,
                accessToken=folio.access_token,
                language=folio.lang if folio.lang else None,
            )
        else:
            raise MissingError(_("Folio not found"))

    @restapi.method(
        [
            (
                [
                    "/<int:folio_id>/adults",
                ],
                "GET",
            )
        ],
        output_param=Datamodel("pms.checkin.partner.info", is_list=True),
        auth="jwt_api_pms",
    )
    def get_folio_adults(self, folio_id):
        folio_record = (
            self.env["pms.folio"]
            .sudo()
            .search(
                [
                    ("id", "=", folio_id),
                ]
            )
        )
        if not folio_record:
            raise MissingError(_("Folio not found"))
        pms_api_check_access(user=self.env.user, records=folio_record)
        result = []
        for checkin_partner_record in folio_record.checkin_partner_ids:
            if is_adult(checkin_partner_record.birthdate_date):
                result.append(
                    self.env.datamodels["pms.checkin.partner.info"](
                        id=checkin_partner_record.id,
                        name=checkin_partner_record.name or "",
                        firstname=checkin_partner_record.firstname or "",
                        lastname=checkin_partner_record.lastname or "",
                        lastname2=checkin_partner_record.lastname2 or "",
                    )
                )
        return result

    @restapi.method(
        [
            (
                [
                    "/",
                ],
                "GET",
            )
        ],
        input_param=Datamodel("pms.folio.search.param", is_list=False),
        output_param=Datamodel("pms.folio.short.info", is_list=True),
        auth="jwt_api_pms",
    )
    def get_folios(self, folio_search_param):  # noqa: C901
        domain_fields = []
        result_folios = []
        pms_property_id = int(folio_search_param.pmsPropertyId)
        domain_fields.append(("pms_property_id", "=", pms_property_id))

        order_field = "write_date desc"
        if folio_search_param.last:
            order_field = "create_date desc"

        # ---------------------------------------------------------
        # Date range (by nights) -> translate to folio ids,
        # then filter reservations by folio_id
        # ---------------------------------------------------------
        if folio_search_param.dateTo and folio_search_param.dateFrom:
            date_from = fields.Date.from_string(folio_search_param.dateFrom)
            date_to = fields.Date.from_string(folio_search_param.dateTo)

            dates = [
                date_from + timedelta(days=x)
                for x in range(0, (date_to - date_from).days + 1)
            ]

            self.env.cr.execute(
                """
                SELECT folio.id
                FROM    pms_reservation_line  night
                        LEFT JOIN pms_reservation reservation
                            ON reservation.id = night.reservation_id
                        LEFT JOIN pms_folio folio
                            ON folio.id = reservation.folio_id
                WHERE   (night.pms_property_id = %s)
                    AND (night.date in %s)
                GROUP BY folio.id
                """,
                (pms_property_id, tuple(dates)),
            )
            folio_ids = [x[0] for x in self.env.cr.fetchall()]
            domain_fields.append(("folio_id", "in", folio_ids))

        # ---------------------------------------------------------
        # Create date range (reservation create_date)
        # ---------------------------------------------------------
        if folio_search_param.createDateFrom and folio_search_param.createDateTo:
            domain_fields += [
                (
                    "create_date",
                    ">=",
                    datetime.strptime(
                        folio_search_param.createDateFrom, "%Y-%m-%d %H:%M:%S"
                    ),
                ),
                (
                    "create_date",
                    "<=",
                    datetime.strptime(
                        folio_search_param.createDateTo, "%Y-%m-%d %H:%M:%S"
                    ),
                ),
            ]

        # ---------------------------------------------------------
        # Dynamic parts (each element is a VALID domain)
        # We'll AND them all together at the end.
        # ---------------------------------------------------------
        parts = []
        today = fields.Date.today()

        if folio_search_param.last:
            parts.append([("checkin", ">=", today)])

        if folio_search_param.ids:
            parts.append([("folio_id", "in", folio_search_param.ids)])

        if folio_search_param.lastUpdateFrom:
            last_update_from = fields.Datetime.from_string(
                folio_search_param.lastUpdateFrom
            )
            parts.append([("write_date", ">=", last_update_from)])

        if folio_search_param.checkinDate:
            checkin_date = fields.Date.from_string(folio_search_param.checkinDate)
            parts.append([("checkin", "=", checkin_date)])

        if folio_search_param.checkoutDate:
            checkout_date = fields.Date.from_string(folio_search_param.checkoutDate)
            parts.append([("checkout", "=", checkout_date)])

        # These are simple AND conditions -> no expression.AND needed
        if folio_search_param.pendingCheckin:
            parts.append(
                [
                    ("state", "in", ("confirm", "arrival_delayed")),
                    ("reservation_type", "!=", "out"),
                ]
            )

        if folio_search_param.completedCheckin:
            parts.append(
                [
                    ("state", "=", "onboard"),
                    ("reservation_type", "!=", "out"),
                ]
            )

        if folio_search_param.pendingCheckout:
            parts.append(
                [
                    ("state", "not in", ("cancel", "done")),
                    ("reservation_type", "!=", "out"),
                ]
            )

        if folio_search_param.completedCheckout:
            parts.append(
                [
                    ("state", "=", "done"),
                    ("reservation_type", "!=", "out"),
                ]
            )

        # Free-text filter: email OR (name/partner/mobile/external_reference...)
        if folio_search_param.filter:
            target = folio_search_param.filter
            if "@" in target:
                parts.append([("email", "ilike", target)])
            elif len(target.replace(" ", "")) < 3:
                # Free-text searches of 1-2 chars explode into unanchored
                # unaccent ILIKE scans that have taken down the production
                # database; return no results instead (hot-patch 2026-06-15).
                parts.append(expression.FALSE_DOMAIN)
            else:
                spaced = "%".join(target.split(" "))
                subdomains = [
                    [("name", "ilike", target)],
                    [("partner_name", "ilike", spaced)],
                    [("checkin_partner_ids.name", "ilike", spaced)],
                    [("mobile", "ilike", target)],
                    [("external_reference", "ilike", target)],
                ]
                parts.append(expression.OR(subdomains))

        # filterByState (each case becomes ONE domain part)
        if folio_search_param.filterByState:
            fbs = folio_search_param.filterByState

            if fbs == "checkinYesterday":
                parts.append(
                    [
                        ("state", "in", ("confirm", "arrival_delayed")),
                        ("checkin", "=", today - timedelta(days=1)),
                        ("reservation_type", "!=", "out"),
                    ]
                )

            elif fbs == "pendingCheckinToday":
                parts.append(
                    [
                        ("state", "in", ("confirm", "arrival_delayed")),
                        ("checkin", "=", today),
                        ("reservation_type", "!=", "out"),
                    ]
                )

            elif fbs == "completedCheckinsToday":
                parts.append(
                    [
                        ("state", "=", "onboard"),
                        ("checkin", "=", today),
                        ("reservation_type", "!=", "out"),
                    ]
                )

            elif fbs == "pendingCheckinsTomorrow":
                parts.append(
                    [
                        ("state", "=", "confirm"),
                        ("checkin", "=", today + timedelta(days=1)),
                        ("reservation_type", "!=", "out"),
                    ]
                )

            elif fbs == "pendingCheckoutsToday":
                parts.append(
                    [
                        ("state", "not in", ("cancel", "done")),
                        ("checkout", "=", today),
                        ("reservation_type", "!=", "out"),
                    ]
                )

            elif fbs == "pendingCheckoutsTomorrow":
                parts.append(
                    [
                        ("state", "not in", ("cancel", "done")),
                        ("checkout", "=", today + timedelta(days=1)),
                        ("reservation_type", "!=", "out"),
                    ]
                )

            elif fbs == "completedCheckoutsToday":
                parts.append(
                    [
                        ("state", "=", "done"),
                        ("checkout", "=", today),
                        ("reservation_type", "!=", "out"),
                    ]
                )

            elif fbs == "completedCheckoutsTomorrow":
                parts.append(
                    [
                        ("state", "=", "done"),
                        ("checkout", "=", today + timedelta(days=1)),
                        ("reservation_type", "!=", "out"),
                    ]
                )

            elif fbs == "byCheckin":
                parts.append(
                    [
                        ("state", "in", ("confirm", "arrival_delayed")),
                        ("checkin", "<=", today),
                        ("reservation_type", "!=", "out"),
                    ]
                )

            elif fbs == "byCheckout":
                parts.append(
                    [
                        ("state", "in", ("onboard", "departure_delayed")),
                        ("checkout", "=", today),
                        ("reservation_type", "!=", "out"),
                    ]
                )

            elif fbs == "onBoard":
                parts.append(
                    [
                        ("state", "in", ("onboard", "departure_delayed")),
                        ("reservation_type", "!=", "out"),
                    ]
                )

            elif fbs == "toAssign":
                parts.append(
                    [
                        ("to_assign", "=", True),
                        ("state", "in", ("draft", "confirm", "arrival_delayed")),
                        ("reservation_type", "!=", "out"),
                        ("checkin", ">=", today),
                    ]
                )

            elif fbs == "cancelled":
                parts.append([("state", "=", "cancel")])

            elif fbs == "overbooking":
                parts.append([("overbooking", "=", True)])

        # ---------------------------------------------------------
        # Final domain: AND of base fields + all parts
        # ---------------------------------------------------------
        domain = expression.AND([domain_fields] + parts) if parts else domain_fields

        # ---------------------------------------------------------
        # Query reservations -> folios
        # ---------------------------------------------------------
        reservations_result = (
            self.env["pms.reservation"].sudo().search(domain).mapped("folio_id").ids
        )

        PmsFolioShortInfo = self.env.datamodels["pms.folio.short.info"]
        folios = (
            self.env["pms.folio"]
            .sudo()
            .search(
                [("id", "in", reservations_result)],
                order=order_field,
                limit=folio_search_param.limit,
                offset=folio_search_param.offset,
            )
        )
        pms_api_check_access(user=self.env.user, records=folios)
        for folio in folios:
            property_tz = pytz.timezone(folio.pms_property_id.tz or "UTC")
            create_date_local = pytz.UTC.localize(folio.create_date).astimezone(
                property_tz
            )
            reservations = []
            for reservation in folio.reservation_ids:
                reservations.append(
                    {
                        "id": reservation.id,
                        "checkin": datetime.combine(
                            reservation.checkin, datetime.min.time()
                        ).isoformat(),
                        "checkout": datetime.combine(
                            reservation.checkout, datetime.min.time()
                        ).isoformat(),
                        "stateCode": reservation.state,
                        "cancelledReason": reservation.cancelled_reason
                        if reservation.cancelled_reason
                        else None,
                        "preferredRoomId": reservation.preferred_room_id.id
                        if reservation.preferred_room_id
                        else None,
                        "roomTypeId": reservation.room_type_id.id
                        if reservation.room_type_id
                        else None,
                        "roomTypeClassId": reservation.room_type_id.sudo().class_id.id
                        if reservation.room_type_id
                        else None,
                        "folioSequence": reservation.folio_sequence,
                        "adults": reservation.adults,
                        "priceTotal": round(reservation.price_room_services_set, 2),
                        "pricelistId": reservation.pricelist_id.id
                        if reservation.pricelist_id
                        else None,
                        "saleChannelId": reservation.sale_channel_origin_id.id
                        if reservation.sale_channel_origin_id
                        else None,
                        "agencyId": reservation.agency_id.id
                        if reservation.agency_id
                        else None,
                        "isSplitted": reservation.splitted,
                        "toAssign": reservation.to_assign,
                        "reservationType": reservation.reservation_type,
                        "nights": reservation.nights,
                        "numServices": len(reservation.service_ids)
                        if reservation.service_ids
                        else 0,
                        "overbooking": reservation.overbooking,
                        "partnerId": reservation.partner_id.id
                        if reservation.partner_id
                        else None,
                        "isReselling": any(
                            line.is_reselling
                            for line in reservation.reservation_line_ids
                        ),
                        "isBlocked": reservation.blocked,
                    }
                )
            result_folios.append(
                PmsFolioShortInfo(
                    id=folio.id,
                    name=folio.name,
                    state=folio.state,
                    partnerName=folio.partner_name if folio.partner_name else None,
                    partnerPhone=folio.mobile if folio.mobile else None,
                    partnerEmail=folio.email if folio.email else None,
                    amountTotal=round(folio.amount_total, 2),
                    pendingAmount=round(folio.pending_amount, 2),
                    reservations=[] if not reservations else reservations,
                    paymentStateCode=folio.payment_state,
                    paymentStateDescription=dict(
                        folio.fields_get(["payment_state"])["payment_state"][
                            "selection"
                        ]
                    )[folio.payment_state],
                    reservationType=folio.reservation_type,
                    closureReasonId=folio.closure_reason_id,
                    agencyId=folio.agency_id.id if folio.agency_id else None,
                    pricelistId=folio.pricelist_id.id if folio.pricelist_id else None,
                    saleChannelId=folio.sale_channel_origin_id.id
                    if folio.sale_channel_origin_id
                    else None,
                    firstCheckin=str(folio.first_checkin),
                    lastCheckout=str(folio.last_checkout),
                    createHour=create_date_local.strftime("%H:%M"),
                    createDate=create_date_local.isoformat(),
                )
            )
        return result_folios

    @restapi.method(
        [
            (
                [
                    "/<int:folio_id>/transactions",
                ],
                "GET",
            )
        ],
        input_param=Datamodel("pms.search.param"),
        output_param=Datamodel("pms.transaction.info", is_list=True),
        auth="jwt_api_pms",
    )
    def get_folio_transactions(self, folio_id, pms_search_param):
        domain = list()
        domain.append(("id", "=", folio_id))
        if pms_search_param.pmsPropertyId:
            domain.append(("pms_property_id", "=", pms_search_param.pmsPropertyId))
        folio = self.env["pms.folio"].sudo().search(domain)
        pms_api_check_access(user=self.env.user, records=folio)
        transactions = []
        PmsTransactionInfo = self.env.datamodels["pms.transaction.info"]
        if not folio:
            pass
        else:
            # if folio.payment_state == "not_paid":
            #     pass
            # else:
            if folio.payment_ids:
                for payment in folio.payment_ids.filtered(
                    lambda p: p.state == "posted"
                ):
                    downpayment_invoice = next(
                        (
                            inv
                            for inv in payment.reconciled_invoice_ids
                            if inv._is_downpayment()
                        ),
                        None,
                    )
                    payment._compute_pms_api_transaction_type()
                    payment_amount = payment.amount
                    if payment.currency_id != folio.company_id.currency_id:
                        payment_amount = payment.currency_id._convert(
                            payment.amount,
                            folio.company_id.currency_id,
                            folio.company_id,
                            payment.date,
                        )
                    transactions.append(
                        PmsTransactionInfo(
                            id=payment.id,
                            amount=round(payment_amount, 2),
                            journalId=payment.journal_id.id,
                            date=datetime.combine(
                                payment.date, datetime.min.time()
                            ).isoformat(),
                            transactionType=payment.pms_api_transaction_type,
                            partnerId=payment.partner_id.id
                            if payment.partner_id
                            else None,
                            partnerName=payment.partner_id.name
                            if payment.partner_id
                            else None,
                            reference=payment.ref if payment.ref else None,
                            paymentReference=payment.payment_reference or "",
                            isReconcilied=payment.is_matched,
                            downPaymentInvoiceId=downpayment_invoice.id
                            if downpayment_invoice
                            else None,
                        )
                    )
        return transactions

    @restapi.method(
        [
            (
                [
                    "/<int:folio_id>/charge",
                ],
                "POST",
            )
        ],
        input_param=Datamodel("pms.transaction.info", is_list=False),
        auth="jwt_api_pms",
    )
    def create_folio_charge(self, folio_id, pms_account_payment_info):
        folio = self.env["pms.folio"].sudo().browse(folio_id)
        pms_api_check_access(user=self.env.user, records=folio)
        partner_id = (
            self.env["res.partner"].sudo().browse(pms_account_payment_info.partnerId)
        )
        journal = (
            self.env["account.journal"]
            .sudo()
            .browse(pms_account_payment_info.journalId)
        )
        pms_api_check_access(user=self.env.user, records=journal)
        reservations = (
            self.env["pms.reservation"]
            .sudo()
            .browse(pms_account_payment_info.reservationIds)
            if pms_account_payment_info.reservationIds
            else False
        )
        pms_api_check_access(user=self.env.user, records=reservations)
        if journal.type == "cash":
            # REVIEW: Temporaly, if not cash session open,
            # create a new one automatically
            # Review this in pms_folio_service (/charge & /refund)
            # and in pms_transaction_service (POST)
            last_session = self._get_last_cash_session(journal_id=journal.id)
            if not last_session or last_session.is_complete:
                self._action_open_cash_session(
                    pms_property_id=folio.pms_property_id.id,
                    amount=last_session.balance_end_real,
                    journal_id=journal.id,
                    force=False,
                )
        payment_method_line = self._get_pms_payment_method_line(journal)
        self.env["pms.folio"].sudo().do_payment(
            payment_method_line,
            self.env.user,
            pms_account_payment_info.amount,
            folio,
            reservations=reservations,
            services=False,
            partner=partner_id,
            date=datetime.strptime(pms_account_payment_info.date, "%Y-%m-%d"),
        )
        folio_transactions = folio.payment_ids.filtered(
            lambda p: p.pms_api_transaction_type == "customer_inbound"
        )
        return folio_transactions.ids

    @restapi.method(
        [
            (
                [
                    "/<int:folio_id>/refund",
                ],
                "POST",
            )
        ],
        input_param=Datamodel("pms.transaction.info", is_list=False),
        auth="jwt_api_pms",
    )
    def create_folio_refund(self, folio_id, pms_account_payment_info):
        folio = self.env["pms.folio"].sudo().browse(folio_id)
        pms_api_check_access(user=self.env.user, records=folio)
        partner_id = (
            self.env["res.partner"].sudo().browse(pms_account_payment_info.partnerId)
        )
        journal = (
            self.env["account.journal"]
            .sudo()
            .browse(pms_account_payment_info.journalId)
        )
        pms_api_check_access(user=self.env.user, records=journal)
        if journal.type == "cash":
            # REVIEW: Temporaly, if not cash session open,
            # create a new one automatically
            # Review this in pms_folio_service (/charge & /refund)
            # and in pms_transaction_service (POST)
            last_session = self._get_last_cash_session(journal_id=journal.id)
            if not last_session or last_session.is_complete:
                self._action_open_cash_session(
                    pms_property_id=folio.pms_property_id.id,
                    amount=last_session.balance_end_real,
                    journal_id=journal.id,
                    force=False,
                )
        self.env["pms.folio"].sudo().do_refund(
            journal,
            journal.suspense_account_id,
            self.env.user,
            pms_account_payment_info.amount,
            folio,
            reservations=False,
            services=False,
            partner=partner_id,
            date=datetime.strptime(pms_account_payment_info.date, "%Y-%m-%d"),
            ref=pms_account_payment_info.reference,
        )

    @restapi.method(
        [
            (
                [
                    "/<int:folio_id>/reservations",
                ],
                "GET",
            )
        ],
        output_param=Datamodel("pms.reservation.short.info", is_list=True),
        auth="jwt_api_pms",
    )
    def get_folio_reservations(self, folio_id):
        folio = self.env["pms.folio"].sudo().browse(folio_id)
        if not folio.exists():
            raise MissingError(_("Folio not found"))
        pms_api_check_access(user=self.env.user, records=folio)
        reservations = []
        PmsReservationShortInfo = self.env.datamodels["pms.reservation.short.info"]
        if folio.reservation_ids:
            for reservation in sorted(
                folio.reservation_ids, key=lambda r: r.folio_sequence
            ):
                reservation_room_type_class_id = (
                    self.env["pms.room.type.class"]
                    .sudo()
                    .browse(reservation.room_type_id.class_id.id)
                )
                company_currency = (
                    True
                    if reservation.pricelist_id.currency_id
                    != reservation.company_id.currency_id
                    else False
                )
                reservations.append(
                    PmsReservationShortInfo(
                        id=reservation.id,
                        boardServiceId=reservation.board_service_id.id
                        if reservation.board_service_id
                        else None,
                        checkin=datetime.combine(
                            reservation.checkin, datetime.min.time()
                        ).isoformat(),
                        checkout=datetime.combine(
                            reservation.checkout, datetime.min.time()
                        ).isoformat(),
                        roomTypeId=reservation.room_type_id.id
                        if reservation.room_type_id
                        else None,
                        roomTypeClassId=reservation_room_type_class_id
                        if reservation_room_type_class_id
                        else None,
                        preferredRoomId=reservation.preferred_room_id.id
                        if reservation.preferred_room_id
                        else None,
                        name=reservation.name,
                        adults=reservation.adults,
                        stateCode=reservation.state,
                        stateDescription=dict(
                            reservation.fields_get(["state"])["state"]["selection"]
                        )[reservation.state],
                        children=reservation.children if reservation.children else 0,
                        readyForCheckin=reservation.ready_for_checkin,
                        allowedCheckout=reservation.allowed_checkout,
                        isSplitted=reservation.splitted,
                        priceTotal=round(
                            reservation.price_room_services_set
                            if company_currency
                            else reservation.pricelist_id.currency_id._convert(
                                reservation.price_room_services_set,
                                reservation.company_id.currency_id,
                                reservation.company_id,
                                fields.Date.today(),
                            ),
                            2,
                        ),
                        folioSequence=reservation.folio_sequence
                        if reservation.folio_sequence
                        else None,
                        pricelistId=reservation.pricelist_id,
                        servicesCount=sum(
                            reservation.service_ids.filtered(
                                lambda x: not x.is_board_service
                            ).mapped("product_qty")
                        ),
                        nights=reservation.nights,
                        numServices=len(reservation.service_ids)
                        if reservation.service_ids
                        else 0,
                        toAssign=reservation.to_assign,
                        overbooking=reservation.overbooking,
                        isBlocked=reservation.blocked,
                        reservationType=reservation.reservation_type,
                        segmentationId=reservation.segmentation_ids[0].id
                        if reservation.segmentation_ids
                        else None,
                        isOverNightRoom=reservation.overnight_room,
                        partnerId=reservation.partner_id.id
                        if reservation.partner_id
                        else None,
                    )
                )
        return reservations

    @restapi.method(
        [
            (
                [
                    "/<int:folio_id>/reservations",
                ],
                "POST",
            )
        ],
        input_param=Datamodel("pms.folio.info", is_list=False),
        auth="jwt_api_pms",
    )
    def create_folio_reservations(self, folio_id, folio_info):
        folio_record = self.env["pms.folio"].sudo().search([("id", "=", folio_id)])
        if not folio_record:
            raise MissingError(_("Folio not found"))
        pms_api_check_access(user=self.env.user, records=folio_record)
        for reservation in folio_info.reservations:
            vals = {
                "folio_id": folio_record.id,
                "pms_property_id": folio_record.pms_property_id.id,
                "checkin": datetime.strptime(reservation.checkin, "%Y-%m-%d").date(),
                "checkout": datetime.strptime(reservation.checkout, "%Y-%m-%d").date(),
                "room_type_id": reservation.roomTypeId,
                "adults": reservation.adults,
                "children": reservation.children or 0,
                "board_service_id": reservation.boardServiceId,
                "preferred_room_id": reservation.preferredRoomId
                if reservation.preferredRoomId
                else None,
                "splitted": reservation.isSplitted if reservation.isSplitted else False,
                "reservation_type": reservation.reservationType or "normal",
            }
            # Same as in create_folio: without a pricelist, let pms compute it
            # (agency, partner, folio, then property default) instead of
            # storing an empty one.
            if folio_info.pricelistId:
                vals["pricelist_id"] = folio_info.pricelistId
            self.env["pms.reservation"].sudo().create(vals)

    @restapi.method(
        [
            (
                [
                    "/",
                ],
                "POST",
            )
        ],
        input_param=Datamodel("pms.folio.info", is_list=False),
        auth="jwt_api_pms",
    )
    def create_folio(self, pms_folio_info):  # noqa: C901
        pms_property = (
            self.env["pms.property"].sudo().browse(pms_folio_info.pmsPropertyId)
        )
        pms_api_check_access(user=self.env.user, records=pms_property)
        external_app = self.env.user.pms_api_client
        log_payload = pms_folio_info
        min_checkin_payload = min(
            pms_folio_info.reservations, key=lambda x: x.checkin
        ).checkin
        max_checkout_payload = max(
            pms_folio_info.reservations, key=lambda x: x.checkout
        ).checkout
        try:
            if pms_folio_info.externalReference and external_app:
                # If folio exists (external_reference + pms_property_id)
                # ignore the creation of the folio and log the payload
                # with "duplicate" mensaje
                folio = (
                    self.env["pms.folio"]
                    .sudo()
                    .search(
                        [
                            (
                                "external_reference",
                                "=",
                                pms_folio_info.externalReference,
                            ),
                            ("pms_property_id", "=", pms_folio_info.pmsPropertyId),
                            ("agency_id", "=", pms_folio_info.agencyId),
                        ]
                    )
                )
                if folio:
                    _logger.info(
                        "Folio with external reference %s"
                        " and property %s already exists",
                        pms_folio_info.externalReference,
                        pms_folio_info.pmsPropertyId,
                    )
                    raise ValidationError(_("Folio already exists"))
            agency = False
            if pms_folio_info.agencyId:
                agency = self.env["res.partner"].sudo().browse(pms_folio_info.agencyId)
            if pms_folio_info.reservationType == "out":
                vals = {
                    "pms_property_id": pms_folio_info.pmsPropertyId,
                    "reservation_type": pms_folio_info.reservationType,
                    "closure_reason_id": pms_folio_info.closureReasonId,
                    "out_service_description": pms_folio_info.outOfServiceDescription
                    if pms_folio_info.outOfServiceDescription
                    else None,
                }
            else:
                vals = {
                    "pms_property_id": pms_folio_info.pmsPropertyId,
                    "agency_id": self.get_channel_origin_id(
                        pms_folio_info.saleChannelId, pms_folio_info.agencyId
                    )[1],
                    "sale_channel_origin_id": self.get_channel_origin_id(
                        pms_folio_info.saleChannelId, pms_folio_info.agencyId
                    )[0],
                    "reservation_type": pms_folio_info.reservationType or "normal",
                    "external_reference": pms_folio_info.externalReference,
                    "internal_comment": pms_folio_info.internalComment,
                    "lang": self.get_language(pms_folio_info.language),
                }

                if pms_folio_info.partnerId:
                    vals.update(
                        {
                            "partner_id": pms_folio_info.partnerId,
                        }
                    )
                else:
                    if pms_folio_info.partnerName:
                        vals.update(
                            {
                                "partner_name": pms_folio_info.partnerName,
                            }
                        )
                    if pms_folio_info.partnerPhone:
                        vals.update(
                            {
                                "mobile": pms_folio_info.partnerPhone,
                            }
                        )
                    if pms_folio_info.partnerEmail:
                        vals.update(
                            {
                                "email": pms_folio_info.partnerEmail,
                            }
                        )
            folio = self.env["pms.folio"].sudo().create(vals)
            for reservation in pms_folio_info.reservations:
                # If not set board service search a default board service by pricelist

                commision_percent_to_deduct = 0
                if external_app and agency and agency.commission_type == "subtract":
                    commision_percent_to_deduct = agency.default_commission
                vals = {
                    "folio_id": folio.id,
                    "room_type_id": reservation.roomTypeId,
                    "pms_property_id": pms_folio_info.pmsPropertyId,
                    "external_reference": pms_folio_info.externalReference,
                    "board_service_id": self.get_board_service_id(
                        pricelist_id=pms_folio_info.pricelistId,
                        pms_property_id=pms_folio_info.pmsPropertyId,
                        board_service_id=reservation.boardServiceId,
                    ),
                    "adults": reservation.adults,
                    "reservation_type": pms_folio_info.reservationType or "normal",
                    "children": reservation.children,
                    "preconfirm": pms_folio_info.preconfirm,
                    "blocked": True if external_app else False,
                    "partner_requests": reservation.partnerRequests or "",
                }
                # Invitations can be created without choosing a pricelist
                # (pricelistId 0 or null). An explicit empty value would win
                # over the pms compute (agency, partner, folio, then property
                # default), and every later price request of the reservation
                # (e.g. adding a service) would fail.
                if pms_folio_info.pricelistId:
                    vals["pricelist_id"] = pms_folio_info.pricelistId
                # The guest of each reservation can differ from the folio
                # holder (e.g. company folios with the occupant name sent
                # per reservation)
                if reservation.partnerName:
                    vals["partner_name"] = reservation.partnerName
                if reservation.partnerEmail:
                    vals["email"] = reservation.partnerEmail
                if reservation.partnerPhone:
                    vals["mobile"] = reservation.partnerPhone
                if reservation.preferredRoomId:
                    vals["preferred_room_id"] = reservation.preferredRoomId
                if reservation.reservationLines:
                    vals_lines = []
                    # When a board service is set via external api, the
                    # incoming reservation price represents the full
                    # package (room + board). Compute the board portion
                    # per date with the same pricing logic the auto-
                    # computed pms.service.line will use, so we can
                    # subtract it cleanly and leave the room price.
                    board_day_prices = {}
                    if external_app and vals.get("board_service_id"):
                        board = (
                            self.env["product.template"]
                            .sudo()
                            .browse(vals["board_service_id"])
                        )
                        pms_api_check_access(user=self.env.user, records=board)
                        for rline in reservation.reservationLines:
                            board_day_prices[rline.date] = board.with_context(
                                room_type_id=reservation.roomTypeId
                            )._get_billed_day_price(
                                pricelist=folio.pricelist_id,
                                consumption_date=rline.date,
                                pms_property_id=folio.pms_property_id.id,
                                adults=reservation.adults,
                                children=reservation.children,
                                partner_id=folio.partner_id.id
                                if folio.partner_id
                                else False,
                                fiscal_position=folio.fiscal_position_id,
                                company=folio.company_id,
                            )
                    for reservationLine in reservation.reservationLines:
                        # HOTFIX TO CONVERT PRICE IN PROPERTY CHANNEL CURRENCY
                        if pms_property.channel_currency_id and external_app:
                            reservationLine.price = (
                                reservationLine.price
                                / pms_property.channel_currency_id.rate
                            )
                        price = reservationLine.price - (
                            commision_percent_to_deduct * reservationLine.price / 100
                        )
                        vals_lines.append(
                            (
                                0,
                                0,
                                {
                                    "date": reservationLine.date,
                                    "price": price
                                    - board_day_prices.get(reservationLine.date, 0),
                                    "discount": reservationLine.discount,
                                },
                            )
                        )
                    vals["reservation_line_ids"] = vals_lines
                # Send the stay dates also when the nights come in the payload:
                # with a board service the room is assigned before checkin and
                # checkout are computed from the lines, i.e. for today, and it
                # could land on a room already taken on the real dates.
                vals["checkin"] = reservation.checkin
                vals["checkout"] = reservation.checkout

                reservation_record = (
                    self.env["pms.reservation"]
                    .with_context(
                        skip_compute_board_service_ids=False if external_app else True,
                        force_overbooking=True if external_app else False,
                        force_write_blocked=True if external_app else False,
                    )
                    .sudo()
                    .create(vals)
                )
                if reservation.services:
                    for service in reservation.services:
                        if service.serviceLines:
                            vals = {
                                "product_id": service.productId,
                                "reservation_id": reservation_record.id,
                                "is_board_service": service.isBoardService,
                                **self.env["pms.folio"]._board_guest_type_vals(
                                    service.productId, service.isBoardService
                                ),
                                "service_line_ids": [
                                    (
                                        0,
                                        False,
                                        {
                                            "date": line.date,
                                            "price_unit": line.priceUnit,
                                            "discount": line.discount or 0,
                                            "day_qty": line.quantity,
                                        },
                                    )
                                    for line in service.serviceLines
                                ],
                            }
                            self.env["pms.service"].sudo().create(vals)
                        else:
                            product = (
                                self.env["product.product"]
                                .sudo()
                                .browse(service.productId)
                            )
                            if not product.exists():
                                raise MissingError(_("Product not found"))
                            pms_api_check_access(user=self.env.user, records=product)
                            vals = {
                                "product_id": service.productId,
                                "reservation_id": reservation_record.id,
                                "discount": service.discount or 0,
                            }
                            new_service = self.env["pms.service"].sudo().create(vals)
                            # REVIEW (ExternalApps integration):
                            # For per-day products, ExternalApps sends `priceUnit`
                            # as the total price for all days, so it must be
                            # divided by the number of days.
                            # For per-person services, `qty` is already sent
                            # as persons per day.
                            price_unit = service.priceUnit
                            if pms_property.channel_currency_id:
                                price_unit = (
                                    price_unit
                                    / pms_property.channel_currency_id.rate
                                )
                            if external_app and (
                                product.per_day
                                and product.consumed_on in ("before", "after")
                            ):
                                days = (
                                    reservation_record.checkout
                                    - reservation_record.checkin
                                ).days
                                new_service.service_line_ids.write(
                                    {
                                        "day_qty": service.quantity,
                                        "price_unit": round(price_unit / days, 2),
                                        "discount": service.discount or 0,
                                    }
                                )
                            else:
                                new_service.service_line_ids.write(
                                    {
                                        "discount": service.discount or 0,
                                        "price_unit": price_unit,
                                        "day_qty": service.quantity,
                                    }
                                )
                # Force compute board service default if not board service is set
                # REVIEW: Precharge the board service in the app form?
                if not reservation_record.board_service_id:
                    reservation_record.with_context(
                        skip_compute_board_service_ids=False,
                        force_write_blocked=True if external_app else False,
                    )._compute_board_service_id()
                if reservation.stateCode == "cancel":
                    reservation_record.action_cancel()
            # Apply loyalty discount
            for reservation in folio.reservation_ids:
                service_discount_cmds = self.get_autoinclude_loyalty_by_code(
                    reservation, pms_folio_info.internalComment or ""
                )
                if len(service_discount_cmds) > 0:
                    reservation.write({"service_ids": service_discount_cmds})
            pms_folio_info.transactions = self.normalize_payments_structure(
                pms_folio_info, folio
            )
            if pms_folio_info.transactions:
                self.compute_transactions(folio, pms_folio_info.transactions)
            if pms_folio_info.state == "cancel":
                folio.action_cancel()
            # REVIEW: analyze how to integrate the sending of mails from the API
            # with the configuration of the automatic mails pms
            # &
            # the sending of mail should be a specific call
            # once the folio has been created?
            if folio and folio.email and pms_folio_info.sendConfirmationMail:
                template = folio.pms_property_id.property_confirmed_template
                if not template:
                    raise ValidationError(
                        _("There is no confirmation template for this property")
                    )
                email_values = {
                    "email_to": folio.email,
                    "email_from": folio.pms_property_id.email
                    if folio.pms_property_id.email
                    else False,
                    "auto_delete": False,
                }
                template.send_mail(folio.id, force_send=True, email_values=email_values)
            # Mapped room types and dates to call force_api_update_avail
            mapped_room_types = folio.reservation_ids.mapped("room_type_id")
            date_from = min(folio.reservation_ids.mapped("checkin"))
            date_to = max(folio.reservation_ids.mapped("checkout"))
            self.force_api_update_avail(
                pms_property_id=pms_folio_info.pmsPropertyId,
                room_type_ids=mapped_room_types.ids,
                date_from=date_from,
                date_to=date_to,
            )
            if external_app:
                self.env["pms.api.log"].sudo().create(
                    {
                        "pms_property_id": pms_folio_info.pmsPropertyId,
                        "client_id": self.env.user.id,
                        "request": log_payload,
                        "response": folio.id,
                        "status": "success",
                        "request_date": fields.Datetime.now(),
                        "method": "POST",
                        "endpoint": "/folios",
                        "folio_ids": folio.ids,
                        "target_date_from": min_checkin_payload,
                        "target_date_to": max_checkout_payload,
                        "request_type": "folios",
                    }
                )
            return folio.id
        except Exception as e:
            _logger.error(
                "Error creating folio from API: %s",
                e,
                exc_info=True,
            )
            self.env["pms.api.log"].sudo().create(
                {
                    "pms_property_id": pms_folio_info.pmsPropertyId,
                    "client_id": self.env.user.id,
                    "request": log_payload,
                    "response": e,
                    "status": "error",
                    "request_date": fields.Datetime.now(),
                    "method": "POST",
                    "endpoint": "/folios",
                    "folio_ids": [],
                    "target_date_from": min_checkin_payload,
                    "target_date_to": max_checkout_payload,
                    "request_type": "folios",
                }
            )
            if not external_app:
                raise ValidationError(_("Error creating folio from API: %s") % e) from e
            else:
                return 0

    def compute_transactions(self, folio, transactions):
        for transaction in transactions:
            # Neobookings sends back the payments the PMS reported to it
            if (
                self.env["pms.neobookings.payment.request"]
                .sudo()
                ._is_neobookings_echo(folio, transaction)
            ):
                continue
            reference = folio.name + " - "
            if transaction.reference:
                reference += transaction.reference
            else:
                raise ValidationError(_("The transaction reference is required"))
            journal = (
                self.env["account.journal"]
                .sudo()
                .search([("id", "=", transaction.journalId)])
            )
            pms_api_check_access(user=self.env.user, records=journal)
            if not journal:
                ota_conf = (
                    self.env["ota.property.settings"]
                    .sudo()
                    .search(
                        [
                            ("pms_property_id", "=", folio.pms_property_id.id),
                            ("agency_id", "=", self.env.user.partner_id.id),
                        ]
                    )
                )
                if ota_conf:
                    journal = ota_conf.pms_api_payment_journal_id
            proposed_transaction = (
                self.env["account.payment"]
                .sudo()
                .search(
                    [
                        ("pms_property_id", "=", folio.pms_property_id.id),
                        ("payment_type", "=", transaction.transactionType),
                        ("folio_ids", "in", folio.id),
                        ("ref", "ilike", reference),
                        ("state", "=", "posted"),
                        ("create_uid", "=", self.env.user.id),
                        ("journal_id", "=", journal.id),
                    ]
                )
            )
            if (
                not proposed_transaction
                or proposed_transaction.amount != transaction.amount
            ):
                if proposed_transaction:
                    proposed_transaction.action_draft()
                    proposed_transaction.amount = transaction.amount
                    proposed_transaction.action_post()
                else:
                    if transaction.transactionType == "inbound":
                        payment_method_line = self._get_pms_payment_method_line(journal)
                        folio.sudo().do_payment(
                            payment_method_line,
                            self.env.user,
                            transaction.amount,
                            folio,
                            reservations=False,
                            services=False,
                            partner=False,
                            date=datetime.strptime(transaction.date, "%Y-%m-%d"),
                            ref=reference,
                        )
                    elif transaction.transactionType == "outbound":
                        folio.do_refund(
                            journal,
                            journal.suspense_account_id,
                            self.env.user,
                            transaction.amount,
                            folio,
                            reservations=False,
                            services=False,
                            partner=False,
                            date=datetime.strptime(transaction.date, "%Y-%m-%d"),
                            ref=reference,
                        )

    @restapi.method(
        [
            (
                [
                    "/p/<int:folio_id>",
                ],
                "PATCH",
            )
        ],
        input_param=Datamodel("pms.folio.info", is_list=False),
        auth="jwt_api_pms",
    )
    # noqa: C901
    def update_folio(self, folio_id, pms_folio_info):
        folio_record = self.env["pms.folio"].sudo().search([("id", "=", folio_id)])
        if not folio_record:
            raise MissingError(_("Folio not found"))
        pms_api_check_access(user=self.env.user, records=folio_record)
        if pms_folio_info.cancelReservations:
            folio_record.action_cancel()
        elif pms_folio_info.confirmReservations:
            for reservation in folio_record.reservation_ids:
                reservation.action_confirm()
        pms_folio_info = self.adjust_board_services_input(pms_folio_info)
        folio_vals = self.env["pms.folio"].create_folio_vals(
            folio_record=folio_record, pms_folio_info=pms_folio_info
        )
        avails = folio_record.reservation_ids.mapped("reservation_line_ids.avail_id")
        if folio_vals:
            folio_record.with_context(skip_compute_service_ids=True).write(folio_vals)
            if avails:
                avails._compute_real_avail()

    # -----------------------------------------------------------------------
    # FOLIO SERVICES---------------------------------------------------------
    # -----------------------------------------------------------------------

    @restapi.method(
        [
            (
                [
                    "/<int:folio_id>/services",
                ],
                "GET",
            )
        ],
        output_param=Datamodel("pms.service.info", is_list=True),
        auth="jwt_api_pms",
    )
    def get_folio_services(self, folio_id):
        folio = self.env["pms.folio"].sudo().search([("id", "=", folio_id)])
        if not folio:
            raise MissingError(_("Folio not found"))
        pms_api_check_access(user=self.env.user, records=folio)
        result_services = []
        PmsServiceInfo = self.env.datamodels["pms.service.info"]
        for reservation in folio.reservation_ids:
            for service in reservation.service_ids:
                PmsServiceLineInfo = self.env.datamodels["pms.service.line.info"]
                company_currency = True
                if folio.currency_id != folio.company_id.currency_id:
                    company_currency = False

                price_total = (
                    service.price_total
                    if company_currency
                    else folio.currency_id._convert(
                        service.price_total,
                        folio.company_id.currency_id,
                        folio.company_id,
                        fields.Date.today(),
                    )
                )
                price_subtotal = (
                    service.price_subtotal
                    if company_currency
                    else folio.currency_id._convert(
                        service.price_subtotal,
                        folio.company_id.currency_id,
                        folio.company_id,
                        fields.Date.today(),
                    )
                )
                price_tax = (
                    service.price_tax
                    if company_currency
                    else folio.currency_id._convert(
                        service.price_tax,
                        folio.company_id.currency_id,
                        folio.company_id,
                        fields.Date.today(),
                    )
                )
                service_lines = []
                for line in service.service_line_ids:
                    service_lines.append(
                        PmsServiceLineInfo(
                            id=line.id,
                            date=datetime.combine(
                                line.date, datetime.min.time()
                            ).isoformat(),
                            priceUnit=round(line.price_unit, 2),
                            discount=line.discount,
                            quantity=line.day_qty,
                        )
                    )
                result_services.append(
                    PmsServiceInfo(
                        id=service.id,
                        reservationId=service.reservation_id,
                        name=service.name,
                        productId=service.product_id.id,
                        quantity=service.product_qty,
                        priceTotal=round(price_total, 2),
                        priceSubtotal=round(price_subtotal, 2),
                        priceTaxes=round(price_tax, 2),
                        discount=round(service.discount, 2),
                        isBoardService=service.is_board_service,
                        serviceLines=service_lines,
                    )
                )
        return result_services

    @restapi.method(
        [
            (
                [
                    "/<int:folio_id>/mail",
                ],
                "GET",
            )
        ],
        input_param=Datamodel("pms.mail.info"),
        output_param=Datamodel("pms.mail.info", is_list=False),
        auth="jwt_api_pms",
    )
    def get_folio_mail(self, folio_id, pms_mail_info):
        folio = self.env["pms.folio"].sudo().browse(folio_id)
        pms_api_check_access(user=self.env.user, records=folio)
        compose_vals = {}
        if pms_mail_info.mailType == "confirm":
            compose_vals = {
                "template_id": folio.pms_property_id.property_confirmed_template.id,
                "model": folio.pms_property_id.property_confirmed_template.model,
                "res_ids": folio.id,
            }
        elif pms_mail_info.mailType == "done":
            compose_vals = {
                "template_id": folio.pms_property_id.property_exit_template.id,
                "model": folio.pms_property_id.property_exit_template.model,
                "res_ids": folio.id,
            }
        elif pms_mail_info.mailType == "cancel":
            # TODO: only send first cancel reservation, not all
            # the template is not ready for multiple reservations
            model = folio.pms_property_id.property_canceled_template.model
            res_ids = (
                folio.id
                if model == "pms.folio"
                else folio.reservation_ids.filtered(lambda r: r.state == "cancel").ids
            )
            compose_vals = {
                "template_id": folio.pms_property_id.property_canceled_template.id,
                "model": model,
                "res_ids": res_ids,
            }
        if not compose_vals:
            raise ValidationError(_("No mail template found for this mail type"))
        values = (
            self.env["mail.compose.message"]
            .sudo()
            .generate_email_for_composer(
                template_id=compose_vals["template_id"],
                res_ids=compose_vals["res_ids"],
                fields=["subject", "body_html"],
            )
        )
        PmsMailInfo = self.env.datamodels["pms.mail.info"]

        return PmsMailInfo(
            bodyMail=values.get("body") or next(iter(values.values()))["body"],
            subject=values.get("subject") or next(iter(values.values()))["subject"],
        )

    @restapi.method(
        [
            (
                [
                    "/<int:folio_id>/send-mail",
                ],
                "POST",
            )
        ],
        input_param=Datamodel("pms.mail.info"),
        auth="jwt_api_pms",
    )
    def send_folio_mail(self, folio_id, pms_mail_info):
        folio = self.env["pms.folio"].sudo().browse(folio_id)
        pms_api_check_access(user=self.env.user, records=folio)
        recipients = pms_mail_info.emailAddresses

        email_values = {
            "email_to": ",".join(recipients) if recipients else False,
            "partner_ids": pms_mail_info.partnerIds
            if pms_mail_info.partnerIds
            else False,
            "recipient_ids": pms_mail_info.partnerIds
            if pms_mail_info.partnerIds
            else False,
            "auto_delete": False,
        }
        if pms_mail_info.bodyMail:
            email_values.update(
                {
                    "body": pms_mail_info.bodyMail,
                    "body_html": pms_mail_info.bodyMail,
                }
            )
        if pms_mail_info.mailType == "confirm":
            template = folio.pms_property_id.property_confirmed_template
            res_id = folio.id
            template.send_mail(res_id, force_send=True, email_values=email_values)
        elif pms_mail_info.mailType == "done":
            template = folio.pms_property_id.property_exit_template
            res_id = folio.id
            template.send_mail(res_id, force_send=True, email_values=email_values)
        if pms_mail_info.mailType == "cancel":
            template = folio.pms_property_id.property_canceled_template
            res_id = folio.id
            template.send_mail(res_id, force_send=True, email_values=email_values)
        return True

    @restapi.method(
        [
            (
                [
                    "/<int:folio_id>/sale-lines",
                ],
                "GET",
            )
        ],
        output_param=Datamodel("pms.folio.sale.line.info", is_list=True),
        auth="jwt_api_pms",
    )
    def get_folio_sale_lines(self, folio_id):
        folio = self.env["pms.folio"].sudo().browse(folio_id)
        pms_api_check_access(user=self.env.user, records=folio)
        sale_lines = []
        if not folio:
            pass
        else:
            PmsFolioSaleLineInfo = self.env.datamodels["pms.folio.sale.line.info"]
            currency_company = True
            if folio.currency_id != folio.company_id.currency_id:
                currency_company = False
            if folio.sale_line_ids:
                for sale_line in folio.sale_line_ids:
                    price_unit = (
                        sale_line.price_unit
                        if currency_company
                        else folio.currency_id._convert(
                            sale_line.price_unit,
                            folio.company_id.currency_id,
                            folio.company_id,
                            fields.Date.today(),
                        )
                    )
                    price_total = (
                        sale_line.price_total
                        if currency_company
                        else folio.currency_id._convert(
                            sale_line.price_total,
                            folio.company_id.currency_id,
                            folio.company_id,
                            fields.Date.today(),
                        )
                    )
                    sale_lines.append(
                        PmsFolioSaleLineInfo(
                            id=sale_line.id if sale_line.id else None,
                            name=sale_line.name if sale_line.name else None,
                            priceUnit=round(price_unit, 2) if price_unit else None,
                            qtyToInvoice=self._get_section_qty_to_invoice(sale_line)
                            if sale_line.display_type == "line_section"
                            else sale_line.qty_to_invoice,
                            qtyInvoiced=sale_line.qty_invoiced
                            if sale_line.qty_invoiced
                            else None,
                            priceTotal=round(price_total, 2) if price_total else None,
                            discount=round(sale_line.discount, 2)
                            if sale_line.discount
                            else None,
                            productQty=sale_line.product_uom_qty
                            if sale_line.product_uom_qty
                            else None,
                            reservationId=sale_line.reservation_id
                            if sale_line.reservation_id
                            else None,
                            serviceId=sale_line.service_id
                            if sale_line.service_id
                            else None,
                            displayType=sale_line.display_type
                            if sale_line.display_type
                            else None,
                            defaultInvoiceTo=sale_line.default_invoice_to
                            if sale_line.default_invoice_to
                            else None,
                            isDownPayment=sale_line.is_downpayment,
                            sectionId=sale_line.section_id
                            and sale_line.section_id.id
                            or None,
                        )
                    )

        return sale_lines

    @restapi.method(
        [
            (
                [
                    "/<int:folio_id>/invoices",
                ],
                "GET",
            )
        ],
        output_param=Datamodel("pms.invoice.info", is_list=True),
        auth="jwt_api_pms",
    )
    def get_folio_invoices(self, folio_id):
        folio = self.env["pms.folio"].sudo().browse(folio_id)
        if not folio.exists():
            raise MissingError(_("Folio not found"))
        pms_api_check_access(user=self.env.user, records=folio)
        invoices = []
        if not folio:
            pass
        else:
            PmsFolioInvoiceInfo = self.env.datamodels["pms.invoice.info"]
            PmsInvoiceLineInfo = self.env.datamodels["pms.invoice.line.info"]
            if folio.move_ids:
                for move in folio.move_ids:
                    currency_company = True
                    if folio.currency_id != folio.company_id.currency_id:
                        currency_company = False
                    move_lines = []
                    for move_line in move.invoice_line_ids:
                        price_unit = (
                            move_line.price_unit
                            if currency_company
                            else folio.currency_id._convert(
                                move_line.price_unit,
                                folio.company_id.currency_id,
                                folio.company_id,
                                fields.Date.today(),
                            )
                        )
                        price_total = (
                            move_line.price_total
                            if currency_company
                            else folio.currency_id._convert(
                                move_line.price_total,
                                folio.company_id.currency_id,
                                folio.company_id,
                                fields.Date.today(),
                            )
                        )
                        move_lines.append(
                            PmsInvoiceLineInfo(
                                id=move_line.id,
                                name=move_line.name if move_line.name else None,
                                quantity=move_line.quantity
                                if move_line.quantity
                                else None,
                                priceUnit=price_unit if price_unit else None,
                                total=round(price_total, 2) if price_total else None,
                                discount=round(move_line.discount, 2)
                                if move_line.discount
                                else None,
                                displayType=move_line.display_type
                                if move_line.display_type
                                else None,
                                saleLineId=move_line.folio_line_ids[0]
                                if move_line.folio_line_ids
                                else None,
                                isDownPayment=move_line.move_id._is_downpayment(),
                            )
                        )
                    move_url = (
                        move.get_proforma_portal_url()
                        if move.state == "draft"
                        else move.get_portal_url()
                    )
                    portal_url = (
                        self.env["ir.config_parameter"].sudo().get_param("web.base.url")
                        + move_url
                    )
                    # TEMP: for draft invoices, surface the autoinvoice_date
                    # computed by pms_autoinvoice for the folio sale lines
                    # bound to this move (or today() if all of them resolve
                    # to manual policy and have no date), so the front-end
                    # can preview when the move will be auto-validated and
                    # stop interpreting a null `date` as a hard block on the
                    # manual invoice-validation flow. Posted moves keep
                    # returning their real invoice_date with the
                    # invoice_date_due fallback. Drop this branch once a
                    # dedicated field (e.g. an explicit can-validate flag or
                    # a display-only invoice-date field) is exposed to the
                    # front-end.
                    if move.state == "draft":
                        autoinvoice_dates = [
                            d
                            for d in move.invoice_line_ids.mapped(
                                "folio_line_ids.autoinvoice_date"
                            )
                            if d
                        ]
                        display_date = (
                            max(autoinvoice_dates)
                            if autoinvoice_dates
                            else fields.Date.today()
                        )
                        invoice_date = display_date.strftime("%d/%m/%Y")
                    else:
                        invoice_date = (
                            move.invoice_date.strftime("%d/%m/%Y")
                            if move.invoice_date
                            else move.invoice_date_due.strftime("%d/%m/%Y")
                            if move.invoice_date_due
                            else None
                        )
                    amount_total = (
                        move.amount_total
                        if currency_company
                        else folio.currency_id._convert(
                            move.amount_total,
                            folio.company_id.currency_id,
                            folio.company_id,
                            fields.Date.today(),
                        )
                    )
                    invoices.append(
                        PmsFolioInvoiceInfo(
                            id=move.id if move.id else None,
                            name=move.name if move.name else None,
                            amount=round(amount_total, 2) if amount_total else None,
                            date=invoice_date,
                            state=move.state if move.state else None,
                            paymentState=move.payment_state
                            if move.payment_state
                            else None,
                            partnerName=move.partner_id.name
                            if move.partner_id.name
                            else None,
                            partnerId=move.partner_id.id
                            if move.partner_id.id
                            else None,
                            moveLines=move_lines if move_lines else None,
                            portalUrl=portal_url,
                            moveType=move.move_type,
                            isReversed=move.payment_state == "reversed",
                            isDownPaymentInvoice=move._is_downpayment(),
                            isSimplifiedInvoice=move.journal_id.is_simplified_invoice,
                            narration=move.narration if move.narration else None,
                        )
                    )
        return invoices

    @restapi.method(
        [
            (
                [
                    "/<int:folio_id>/invoices",
                ],
                "POST",
            )
        ],
        input_param=Datamodel("pms.invoice.info", is_list=False),
        auth="jwt_api_pms",
    )
    def create_folio_invoices(self, folio_id, invoice_info):
        # TODO: Missing payload data:
        # - date format is in invoice_info but dont save
        # - invoice comment is in invoice_info but dont save
        lines_to_invoice_dict = dict()
        for item in invoice_info.saleLines:
            if item.qtyToInvoice:
                lines_to_invoice_dict[item.id] = item.qtyToInvoice

        sale_lines_to_invoice = (
            self.env["folio.sale.line"].sudo().browse(lines_to_invoice_dict.keys())
        )
        pms_api_check_access(user=self.env.user, records=sale_lines_to_invoice)
        for line in sale_lines_to_invoice:
            if line.section_id and line.section_id.id not in sale_lines_to_invoice.ids:
                sale_lines_to_invoice |= line.section_id
                lines_to_invoice_dict[line.section_id.id] = 0
        folio = self.env["pms.folio"].sudo().browse(folio_id)
        line_notes = folio.sale_line_ids.filtered(
            lambda line: line.display_type == "line_note"
            and line.section_id in sale_lines_to_invoice
        )
        for line_note in line_notes:
            if line_note.id not in lines_to_invoice_dict:
                lines_to_invoice_dict[line_note.id] = 0
        folios_to_invoice = sale_lines_to_invoice.folio_id
        invoices = folios_to_invoice._create_invoices(
            lines_to_invoice=lines_to_invoice_dict,
            partner_invoice_id=invoice_info.partnerId,
            final=True,  # To force take into account down payments
        )
        # TODO: Proposed improvement with strong refactoring:
        # modify the folio _create_invoices() method so that it allows specifying any
        # lines field before creation (right now it only allows quantity),
        # avoiding having to review the lines to modify them afterwards
        for item in invoice_info.saleLines:
            if item.id in invoices.invoice_line_ids.mapped("folio_line_ids.id"):
                invoice_line = invoices.invoice_line_ids.filtered(
                    lambda r, _item=item: _item.id in r.folio_line_ids.ids
                    and not any([r.folio_line_ids.is_downpayment])
                    # To avoid modifying down payments description
                )
                if invoice_line:
                    invoice_line.write({"name": item.name})
        if invoice_info.narration:
            invoices.write({"narration": invoice_info.narration})
        return invoices.ids

    # TODO: Used for the temporary function of auto-open cash session
    # (View: charge/refund endpoints)
    def _get_last_cash_session(self, journal_id, pms_property_id=False):
        domain = [("journal_id", "=", journal_id)]
        if pms_property_id:
            domain.append(("pms_property_id", "=", pms_property_id))
        return (
            self.env["account.bank.statement"]
            .sudo()
            .search(
                domain,
                order="date desc, id desc",
                limit=1,
            )
        )

    # TODO: Used for the temporary function of auto-open cash session
    # (View: charge/refund endpoints))
    def _action_open_cash_session(self, pms_property_id, amount, journal_id, force):
        statement = self._get_last_cash_session(
            journal_id=journal_id,
            pms_property_id=pms_property_id,
        )
        if round(statement.balance_end_real, 2) == round(amount, 2) or force:
            self.env["account.bank.statement"].sudo().create(
                {
                    "name": datetime.today().strftime(get_lang(self.env).date_format)
                    + " ("
                    + self.env.user.login
                    + ")",
                    "date": datetime.today(),
                    "balance_start": amount,
                    "journal_id": journal_id,
                    "pms_property_id": pms_property_id,
                }
            )
            diff = round(amount - statement.balance_end_real, 2)
            return {"result": True, "diff": diff}
        else:
            diff = round(amount - statement.balance_end_real, 2)
            return {"result": False, "diff": diff}

    def _get_section_qty_to_invoice(self, sale_line):
        folio = sale_line.folio_id
        if sale_line.display_type == "line_section":
            # Get if the section has a lines to invoice
            seq = sale_line.sequence
            next_line_section = folio.sale_line_ids.filtered(
                lambda line: line.sequence > seq and line.display_type == "line_section"
            )
            if next_line_section:
                return sum(
                    folio.sale_line_ids.filtered(
                        lambda line: line.sequence > seq
                        and line.sequence < next_line_section[0].sequence
                        and line.display_type != "line_section"
                    ).mapped("qty_to_invoice")
                )
            else:
                return sum(
                    folio.sale_line_ids.filtered(
                        lambda line: line.sequence > seq
                        and line.display_type != "line_section"
                    ).mapped("qty_to_invoice")
                )
        return 0

    @restapi.method(
        [
            (
                [
                    "/<int:folio_id>/checkin-partners",
                ],
                "GET",
            )
        ],
        output_param=Datamodel("pms.checkin.partner.info", is_list=True),
        auth="jwt_api_pms",
    )
    def get_folio_checkin_partners(self, folio_id):
        folio = self.env["pms.folio"].sudo().browse(folio_id)
        pms_api_check_access(user=self.env.user, records=folio)
        checkin_partners = []
        if folio:
            PmsCheckinPartnerInfo = self.env.datamodels["pms.checkin.partner.info"]
            for checkin_partner in folio.checkin_partner_ids:
                checkin_partners.append(
                    PmsCheckinPartnerInfo(
                        id=checkin_partner.id,
                        reservationId=checkin_partner.reservation_id.id,
                        name=checkin_partner.name if checkin_partner.name else "",
                        firstname=checkin_partner.firstname
                        if checkin_partner.firstname
                        else None,
                        lastname=checkin_partner.lastname
                        if checkin_partner.lastname
                        else None,
                        lastname2=checkin_partner.lastname2
                        if checkin_partner.lastname2
                        else None,
                        email=checkin_partner.email if checkin_partner.email else "",
                        mobile=checkin_partner.mobile if checkin_partner.mobile else "",
                        documentType=checkin_partner.document_type.id
                        if checkin_partner.document_type
                        else None,
                        documentNumber=checkin_partner.document_number
                        if checkin_partner.document_number
                        else None,
                        # documentExpeditionDate=datetime.combine(
                        #     checkin_partner.document_expedition_date,
                        #     datetime.min.time(),
                        # ).isoformat()
                        # if checkin_partner.document_expedition_date
                        # else None,
                        documentSupportNumber=(
                            checkin_partner._get_api_support_number() or None
                        ),
                        documentCountryId=checkin_partner.document_country_id.id
                        if checkin_partner.document_country_id
                        else None,
                        gender=checkin_partner.gender if checkin_partner.gender else "",
                        birthdate=datetime.combine(
                            checkin_partner.birthdate_date, datetime.min.time()
                        ).isoformat()
                        if checkin_partner.birthdate_date
                        else None,
                        residenceStreet=checkin_partner.street
                        if checkin_partner.street
                        else None,
                        zip=checkin_partner.zip if checkin_partner.zip else None,
                        residenceCity=checkin_partner.city
                        if checkin_partner.city
                        else None,
                        nationality=checkin_partner.nationality_id.id
                        if checkin_partner.nationality_id
                        else None,
                        countryState=checkin_partner.state_id.id
                        if checkin_partner.state_id
                        else None,
                        countryStateName=checkin_partner.state_id.name
                        if checkin_partner.state_id
                        else None,
                        countryId=checkin_partner.country_id.id
                        if checkin_partner.country_id
                        else None,
                        checkinPartnerState=checkin_partner.state,
                        signature=checkin_partner.signature
                        if checkin_partner.signature
                        else None,
                    )
                )
        return checkin_partners

    @restapi.method(
        [
            (
                [
                    "/<int:folio_id>/messages",
                ],
                "GET",
            )
        ],
        auth="jwt_api_pms",
        output_param=Datamodel("pms.message.info", is_list=False),
    )
    def get_folio_reservation_messages(self, folio_id):
        reservation_messages = []
        folio_messages = []
        if folio_id:
            folio = self.env["pms.folio"].sudo().browse(folio_id)
            pms_api_check_access(user=self.env.user, records=folio)
            reservations = folio.reservation_ids
            user_tz = pytz.timezone(self.env.user.tz)
            for messages in reservations.message_ids:
                PmsReservationMessageInfo = self.env.datamodels[
                    "pms.reservation.message.info"
                ]
                for message in messages:
                    reservation_message_date = pytz.UTC.localize(message.date)
                    reservation_message_date = reservation_message_date.astimezone(
                        user_tz
                    )
                    message_body = self.parse_message_body(message)
                    if message.message_type == "email":
                        subject = "Email enviado: " + (message.subject or "")
                    else:
                        subject = message.subject if message.subject else None
                    reservation_messages.append(
                        PmsReservationMessageInfo(
                            reservationId=message.res_id,
                            author=message.author_id.name
                            if message.author_id
                            else message.email_from,
                            message=message_body,
                            subject=subject,
                            date=reservation_message_date.strftime("%d/%m/%y %H:%M:%S"),
                            messageType=message.message_type,
                            authorImageBase64=base64.b64encode(
                                message.author_id.image_128
                            ).decode("utf-8")
                            if message.author_id.image_128
                            else None,
                            authorImageUrl=url_image_pms_api_rest(
                                "res.partner", message.author_id.id, "image_1024"
                            ),
                        )
                    )
            PmsFolioMessageInfo = self.env.datamodels["pms.folio.message.info"]
            for folio_message in folio.message_ids:
                message_body = self.parse_message_body(folio_message)
                if folio_message.message_type == "email":
                    subject = "Email enviado: " + (folio_message.subject or "")
                else:
                    subject = folio_message.subject if folio_message.subject else None
                folio_message_date = pytz.UTC.localize(folio_message.date)
                folio_message_date = folio_message_date.astimezone(user_tz)
                folio_messages.append(
                    PmsFolioMessageInfo(
                        author=folio_message.author_id.name
                        if folio_message.author_id
                        else folio_message.email_from,
                        message=message_body,
                        subject=subject,
                        date=folio_message_date.strftime("%d/%m/%y %H:%M:%S"),
                        messageType=folio_message.message_type,
                        authorImageBase64=base64.b64encode(
                            folio_message.author_id.image_128
                        ).decode("utf-8")
                        if folio_message.author_id.image_128
                        else None,
                        authorImageUrl=url_image_pms_api_rest(
                            "res.partner", folio_message.author_id.id, "image_1024"
                        ),
                    )
                )
            PmsMessageInfo = self.env.datamodels["pms.message.info"]
            return PmsMessageInfo(
                folioMessages=folio_messages,
                reservationMessages=reservation_messages,
            )

    def parse_message_body(self, message):
        message = message.sudo()
        message_body = ""
        if message.body:
            message_body = message.body
        elif message.tracking_value_ids:
            old_value = False
            new_value = False
            for tracking_value in message.tracking_value_ids:
                if tracking_value.field_type == "float":
                    old_value = tracking_value.old_value_float
                    new_value = tracking_value.new_value_float
                elif (
                    tracking_value.field_type == "char"
                    or tracking_value.field_type == "selection"
                    or tracking_value.field_type == "many2one"
                ):
                    old_value = tracking_value.old_value_char
                    new_value = tracking_value.new_value_char
                elif tracking_value.field_type == "datetime":
                    old_value = tracking_value.old_value_datetime
                    new_value = tracking_value.new_value_datetime
                elif tracking_value.field_type == "integer":
                    old_value = tracking_value.old_value_integer
                    new_value = tracking_value.new_value_integer
                elif tracking_value.field_type == "monetary":
                    old_value = tracking_value.old_value_monetary
                    new_value = tracking_value.new_value_monetary
                elif tracking_value.field_type == "text":
                    old_value = tracking_value.old_value_text
                    new_value = tracking_value.new_value_text
                message_body += (
                    "-"
                    + tracking_value.field.field_description
                    + ": "
                    + str(old_value)
                    + " => "
                    + str(new_value)
                )
        return message_body

    def get_channel_origin_id(self, sale_channel_id, agency_id):
        """
        Returns the channel origin id for the given agency
        or website channel if not agency is given
        (TODO change by configuration user api in the future)
        Return de agency sale channel id and agency id tuple
        """
        external_app = self.env.user.pms_api_client
        if sale_channel_id:
            return sale_channel_id, agency_id
        if not agency_id and external_app:
            partner = self.env.user.partner_id
            agency_id = partner.id if partner.is_agency else False
            if not agency_id:
                channel_origin_id = (
                    self.env["pms.sale.channel"]
                    .sudo()
                    .search(
                        [("channel_type", "=", "direct"), ("is_on_line", "=", True)],
                        limit=1,
                    )
                    .id
                )
                return channel_origin_id, False
        agency = self.env["res.partner"].sudo().browse(agency_id)
        if agency:
            return agency.sale_channel_id.id, agency.id
        return False, False

    def get_language(self, lang_code):
        """
        Returns the language for the given language code
        """
        external_app = self.env.user.pms_api_client
        if not external_app:
            return lang_code
        return self.env["pms.folio"]._get_channel_lang(lang_code)

    def get_board_service_id(
        self, pms_property_id, board_service_id=False, pricelist_id=False
    ):
        """
        Returns the board service to include in a reservation: the given one,
        or the default board service of the pricelist if none is given
        """
        board_service = self.env["product.template"]
        if board_service_id and self.env.user.pms_api_client:
            # An API client may still send the ids of the board services before
            # they were products (temporary, see pms.board.service.legacy).
            legacy = self.env["pms.board.service.legacy"].sudo()
            board_service = legacy._board_service_from_legacy(board_service_id)
            if not board_service:
                board_service = (
                    legacy.with_context(active_test=False)
                    .search([("legacy_id", "=", board_service_id)], limit=1)
                    .board_service_id
                )
        if board_service_id and not board_service:
            board_service = (
                self.env["product.template"]
                .sudo()
                .search(
                    [("id", "=", board_service_id), ("is_board_service", "=", True)]
                )
            )
        elif pricelist_id:
            pricelist = self.env["product.pricelist"].sudo().browse(pricelist_id)
            pms_property = self.env["pms.property"].sudo().browse(pms_property_id)
            default = pricelist.default_board_service_id
            if default in pricelist._get_available_board_services(
                pms_property, False, False
            ):
                board_service = default
        pms_api_check_access(user=self.env.user, records=board_service)
        return board_service.id

    # TEMP

    def _folio_has_locked_invoiced_lines(self, folio):
        """Return True if the folio has posted (non-reversed) customer invoices
        or any sale line with quantity already invoiced. Callers use this to
        surface a specific API error code when a PUT fails because the folio
        cannot be modified due to invoicing."""
        if not folio or not folio.exists():
            return False
        has_posted_invoice = any(
            move.state == "posted"
            and move.move_type == "out_invoice"
            and move.payment_state != "reversed"
            for move in folio.move_ids
        )
        if has_posted_invoice:
            return True
        return any(line.qty_invoiced > 0 for line in folio.sale_line_ids)

    def _raise_folio_invoiced_error(self, error):
        """Re-raise a UserError as a structured API error so external clients
        can react to the specific "folio has invoiced lines" case."""
        raise ValidationError(
            json.dumps(
                {
                    "code": "FOLIO_HAS_INVOICED_LINES",
                    "message": str(error),
                }
            )
        ) from error

    @restapi.method(
        [
            (
                [
                    "/external/<string:external_reference>",
                ],
                "PUT",
            )
        ],
        input_param=Datamodel("pms.folio.info", is_list=False),
        auth="jwt_api_pms",
    )
    def update_put_external_folio(self, external_reference, pms_folio_info):
        external_app = self.env.user.pms_api_client
        log_payload = pms_folio_info
        min_checkin_payload = min(
            pms_folio_info.reservations, key=lambda x: x.checkin
        ).checkin
        max_checkout_payload = max(
            pms_folio_info.reservations, key=lambda x: x.checkout
        ).checkout
        folio = self.env["pms.folio"]
        try:
            folio = (
                self.env["pms.folio"]
                .sudo()
                .search(
                    [
                        ("external_reference", "ilike", external_reference),
                        ("pms_property_id", "=", pms_folio_info.pmsPropertyId),
                    ]
                )
            )
            if not folio or len(folio) > 1:
                raise MissingError(_("Folio not found"))
            pms_api_check_access(user=self.env.user, records=folio)
            self.update_folio_values(folio, pms_folio_info)
            # Force update availability
            mapped_room_types = folio.reservation_ids.mapped("room_type_id")
            date_from = min(folio.reservation_ids.mapped("checkin"))
            date_to = max(folio.reservation_ids.mapped("checkout"))
            self.force_api_update_avail(
                pms_property_id=pms_folio_info.pmsPropertyId,
                room_type_ids=mapped_room_types.ids,
                date_from=date_from,
                date_to=date_to,
            )
            self.env["pms.api.log"].sudo().create(
                {
                    "pms_property_id": pms_folio_info.pmsPropertyId,
                    "client_id": self.env.user.id,
                    "request": log_payload,
                    "response": folio.id,
                    "status": "success",
                    "request_date": fields.Datetime.now(),
                    "method": "PUT",
                    "endpoint": "/folios/external/" + external_reference,
                    "folio_ids": folio.ids,
                    "target_date_from": min_checkin_payload,
                    "target_date_to": max_checkout_payload,
                    "request_type": "folios",
                }
            )
            return folio.id
        except Exception as e:
            _logger.error(
                "Error updating folio from API: %s",
                e,
                exc_info=True,
            )
            self.env["pms.api.log"].sudo().create(
                {
                    "pms_property_id": pms_folio_info.pmsPropertyId,
                    "client_id": self.env.user.id,
                    "request": log_payload,
                    "response": e,
                    "status": "error",
                    "request_date": fields.Datetime.now(),
                    "method": "PUT",
                    "endpoint": "/folios/external/" + external_reference,
                    "folio_ids": [],
                    "target_date_from": min_checkin_payload,
                    "target_date_to": max_checkout_payload,
                    "request_type": "folios",
                }
            )
            if isinstance(e, UserError) and self._folio_has_locked_invoiced_lines(
                folio
            ):
                self._raise_folio_invoiced_error(e)
            if not external_app:
                raise ValidationError(_("Error updating folio from API: %s") % e) from e
            else:
                return 0

    @restapi.method(
        [
            (
                [
                    "/<int:folio_id>",
                ],
                "PUT",
            )
        ],
        input_param=Datamodel("pms.folio.info", is_list=False),
        auth="jwt_api_pms",
    )
    def update_put_folio(self, folio_id, pms_folio_info):
        external_app = self.env.user.pms_api_client
        log_payload = pms_folio_info
        min_checkin_payload = min(
            pms_folio_info.reservations, key=lambda x: x.checkin
        ).checkin
        max_checkout_payload = max(
            pms_folio_info.reservations, key=lambda x: x.checkout
        ).checkout
        folio = self.env["pms.folio"]
        try:
            folio = self.env["pms.folio"].sudo().browse(folio_id)
            if not folio:
                raise MissingError(_("Folio not found"))
            pms_api_check_access(user=self.env.user, records=folio)
            self.update_folio_values(folio, pms_folio_info)
            # Force update availability
            mapped_room_types = folio.reservation_ids.mapped("room_type_id")
            date_from = min(folio.reservation_ids.mapped("checkin"))
            date_to = max(folio.reservation_ids.mapped("checkout"))
            self.force_api_update_avail(
                pms_property_id=pms_folio_info.pmsPropertyId,
                room_type_ids=mapped_room_types.ids,
                date_from=date_from,
                date_to=date_to,
            )
            self.env["pms.api.log"].sudo().create(
                {
                    "pms_property_id": pms_folio_info.pmsPropertyId,
                    "client_id": self.env.user.id,
                    "request": log_payload,
                    "response": folio.id,
                    "status": "success",
                    "request_date": fields.Datetime.now(),
                    "method": "PUT",
                    "endpoint": "/folios" + str(folio_id),
                    "folio_ids": folio.ids,
                    "target_date_from": min_checkin_payload,
                    "target_date_to": max_checkout_payload,
                    "request_type": "folios",
                }
            )

            return folio.id
        except Exception as e:
            _logger.error(
                "Error updating folio from API: %s",
                e,
                exc_info=True,
            )
            self.env["pms.api.log"].sudo().create(
                {
                    "pms_property_id": log_payload.pmsPropertyId,
                    "client_id": self.env.user.id,
                    "request": log_payload,
                    "response": e,
                    "status": "error",
                    "request_date": fields.Datetime.now(),
                    "method": "PUT",
                    "endpoint": "/folios" + str(folio_id),
                    "folio_ids": [],
                    "target_date_from": min_checkin_payload,
                    "target_date_to": max_checkout_payload,
                    "request_type": "folios",
                }
            )
            if isinstance(e, UserError) and self._folio_has_locked_invoiced_lines(
                folio
            ):
                self._raise_folio_invoiced_error(e)
            if not external_app:
                raise ValidationError(_("Error updating folio from API: %s") % e) from e
            else:
                return 0

    def update_folio_values(self, folio, pms_folio_info):  # noqa: C901
        external_app = self.env.user.pms_api_client
        folio_vals = {}
        if pms_folio_info.state == "cancel":
            if folio.state != "cancel":
                draft_invoices = folio.move_ids.filtered(lambda i: i.state == "draft")
                if draft_invoices:
                    draft_invoices.button_cancel()
                folio.action_cancel()
            return folio.id
        # if (
        #     pms_folio_info.confirmReservations
        #     and any(
        #         reservation.state != "confirm"
        #         for reservation in folio.reservation_ids
        #     )
        # ):
        #     for reservation in folio.reservation_ids:
        #         reservation.action_confirm()
        if pms_folio_info.internalComment is not None:
            if not folio.internal_comment:
                folio_vals.update({"internal_comment": pms_folio_info.internalComment})
            elif pms_folio_info.internalComment not in folio.internal_comment:
                folio_vals.update(
                    {
                        "internal_comment": folio.internal_comment
                        + " "
                        + pms_folio_info.internalComment
                    }
                )
        if pms_folio_info.partnerId and folio.partner_id.id != pms_folio_info.partnerId:
            folio_vals.update({"partner_id": pms_folio_info.partnerId})
        elif not pms_folio_info.partnerId:
            if folio.partner_id:
                folio.partner_id = False
        if (
            pms_folio_info.partnerName is not None
            and folio.partner_name != pms_folio_info.partnerName
        ):
            folio_vals.update({"partner_name": pms_folio_info.partnerName})
        if (
            pms_folio_info.partnerEmail is not None
            and folio.email != pms_folio_info.partnerEmail
        ):
            folio_vals.update({"email": pms_folio_info.partnerEmail})
        if (
            pms_folio_info.partnerPhone is not None
            and folio.mobile != pms_folio_info.partnerPhone
        ):
            folio_vals.update({"mobile": pms_folio_info.partnerPhone})
        if (
            self.get_language(pms_folio_info.language)
            and self.get_language(pms_folio_info.language) != folio.lang
        ):
            folio_vals.update({"lang": self.get_language(pms_folio_info.language)})
        if (
            pms_folio_info.pricelistId
            and folio.pricelist_id.id != pms_folio_info.pricelistId
        ):
            folio_vals.update({"pricelist_id": pms_folio_info.pricelistId})
        reservations_vals = []
        if pms_folio_info.reservations:
            reservations_vals = self.wrapper_reservations(
                folio, pms_folio_info.reservations, pms_folio_info.pricelistId
            )
            if reservations_vals:
                update_reservation_ids = []
                for val in reservations_vals:
                    # Cancel the old reservations that have not been
                    # included in the update
                    if val[0] == 1:
                        if val[2].get("state") == "cancel":
                            self.env["pms.reservation"].with_context(
                                force_write_blocked=True
                            ).sudo().browse(val[1]).action_cancel()
                            # delete from reservations_vals the reservation
                            # that has been canceled
                            reservations_vals.pop(reservations_vals.index(val))
                        if val[2].get("state") == "confirm":
                            self.env["pms.reservation"].with_context(
                                force_write_blocked=True,
                                force_overbooking=True if external_app else False,
                            ).sudo().browse(val[1]).action_confirm()
                            # delete from reservations_vals the field state
                            val[2].pop("state")
                        update_reservation_ids.append(val[1])
                    if val[0] == 4:
                        update_reservation_ids.append(val[1])
                # Get old reservations to cancel, filter by created by the user to avoid
                # cancel reservations added manually
                old_reservations_to_cancel = folio.reservation_ids.filtered(
                    lambda r: r.state != "cancel"
                    and r.create_uid.id == self.env.user.id
                    and r.id not in update_reservation_ids
                )
                old_reservations_to_cancel.with_context(
                    modified=True, force_write_blocked=True
                ).action_cancel()
                folio_vals.update({"reservation_ids": reservations_vals})
        if folio_vals:
            folio.with_context(
                skip_compute_board_service_ids=False if external_app else True,
                force_overbooking=True if external_app else False,
                force_write_blocked=True if external_app else False,
            ).write(folio_vals)
        # Compute OTA transactions
        pms_folio_info.transactions = self.normalize_payments_structure(
            pms_folio_info, folio
        )
        if pms_folio_info.transactions:
            self.compute_transactions(folio, pms_folio_info.transactions)

    def normalize_payments_structure(self, pms_folio_info, folio):
        """
        This method use the OTA payment structure to normalize the structure
        and incorporate them in the transactions datamodel param
        """
        if pms_folio_info.transactions:
            # If the payment issuer is the API client,
            # the payment will come in transactions
            # if not, we will have to look in the payload for the
            # payment identifier configured in the OTA
            for transaction in pms_folio_info.transactions:
                if not transaction.journalId:
                    ota_conf = (
                        self.env["ota.property.settings"]
                        .sudo()
                        .search(
                            [
                                ("pms_property_id", "=", pms_folio_info.pmsPropertyId),
                                ("agency_id", "=", self.env.user.partner_id.id),
                            ]
                        )
                    )
                    if not ota_conf:
                        raise ValidationError(
                            _("No OTA configuration found for this property")
                        )
                    if not ota_conf.pms_api_payment_journal_id:
                        raise ValidationError(
                            _(
                                "No payment journal configured for this property for %s"
                                % ota_conf.pms_property_id.name
                            )
                        )
                    transaction.journalId = ota_conf.pms_api_payment_journal_id.id
        elif pms_folio_info.agencyId:
            ota_conf = (
                self.env["ota.property.settings"]
                .sudo()
                .search(
                    [
                        ("pms_property_id", "=", pms_folio_info.pmsPropertyId),
                        ("agency_id", "=", pms_folio_info.agencyId),
                    ]
                )
            )
            # Compute amount total like the sum of the price in reservation lines
            # and the sum of the price in service lines in the pms_folio_info
            amount_total = 0
            for reservation in pms_folio_info.reservations:
                if reservation.reservationLines:
                    amount_total += sum(
                        line.price - (line.price * ((line.discount or 0.0) * 0.01))
                        for line in reservation.reservationLines
                        if line.price
                    )
                if reservation.services:
                    amount_total += sum(
                        service.priceUnit * service.quantity
                        for service in reservation.services
                        if service.priceUnit and service.quantity
                    )

            # TODO: Review where to input the data to identify payments,
            # as partnerRequest in the reservation doesn't seem like the best location.
            if (
                ota_conf
                and ota_conf.pms_api_alowed_payments
                and any(
                    [
                        reservation.partnerRequests
                        and ota_conf.pms_api_payment_identifier
                        in reservation.partnerRequests
                        for reservation in pms_folio_info.reservations
                    ]
                )
            ):
                journal = ota_conf.pms_api_payment_journal_id
                pmsTransactionInfo = self.env.datamodels["pms.transaction.info"]
                pms_folio_info.transactions = [
                    pmsTransactionInfo(
                        journalId=journal.id,
                        transactionType="inbound",
                        amount=round(amount_total, 2),
                        date=fields.Date.today().strftime("%Y-%m-%d"),
                        reference=pms_folio_info.externalReference,
                    )
                ]
        return pms_folio_info.transactions

    def wrapper_reservations(  # noqa: C901
        self, folio, info_reservations, folio_pricelist_id=None
    ):
        """
        This method is used to create or update the reservations in folio
        We try to find the reservation in the folio, if it exists we update it
        if not we create it
        To find the reservation we compare the number of reservations and try
        To return a list of ids with resevations to cancel by modification
        """
        external_app = self.env.user.pms_api_client
        cmds = []
        saved_reservations = folio.reservation_ids
        agency = folio.agency_id
        commision_percent_to_deduct = 0
        if external_app and agency and agency.commission_type == "subtract":
            commision_percent_to_deduct = agency.default_commission
        for info_reservation in info_reservations:
            # Search a reservation in saved_reservations whose sum of
            # night amounts is equal
            # to the sum of night amounts of info_reservation, and dates equal,
            # if we find it we update it
            proposed_reservation = saved_reservations.filtered(
                lambda r, _ir=info_reservation: r.checkin
                == datetime.strptime(_ir.checkin, "%Y-%m-%d").date()
                and r.checkout == datetime.strptime(_ir.checkout, "%Y-%m-%d").date()
                and r.room_type_id.id == _ir.roomTypeId
                and r.adults == _ir.adults
                and r.children == _ir.children
                and r.state != "cancel"
            )
            if proposed_reservation:
                proposed_reservation = proposed_reservation[0]
                saved_reservations -= proposed_reservation[0]
            vals = {}
            new_res = not proposed_reservation
            if new_res:
                vals.update({"folio_id": folio.id})
            if info_reservation.roomTypeId:
                if new_res or (
                    proposed_reservation.room_type_id.id != info_reservation.roomTypeId
                    and proposed_reservation.state in ["draft", "confirm"]
                ):
                    vals.update({"room_type_id": info_reservation.roomTypeId})
            if info_reservation.checkin:
                if new_res or (
                    proposed_reservation.checkin
                    != datetime.strptime(info_reservation.checkin, "%Y-%m-%d").date()
                    and proposed_reservation.state in ["draft", "confirm"]
                ):
                    vals.update({"checkin": info_reservation.checkin})
            if info_reservation.checkout:
                if new_res or (
                    proposed_reservation.checkout
                    != datetime.strptime(info_reservation.checkout, "%Y-%m-%d").date()
                    and proposed_reservation.state in ["draft", "confirm"]
                ):
                    vals.update({"checkout": info_reservation.checkout})
            # OTAs send the pricelist at folio level on modifications, while the
            # reservation payload may omit it. Fall back to the folio pricelist so
            # reservations re-created by a modification keep the right rate instead
            # of the stale one (symmetric with the create flow).
            reservation_pricelist_id = (
                info_reservation.pricelistId or folio_pricelist_id
            )
            if reservation_pricelist_id:
                if new_res or (
                    proposed_reservation.pricelist_id.id != reservation_pricelist_id
                    and proposed_reservation.state in ["draft", "confirm"]
                ):
                    vals.update({"pricelist_id": reservation_pricelist_id})
            board_service_id = self.get_board_service_id(
                folio.pms_property_id.id,
                info_reservation.boardServiceId,
                reservation_pricelist_id,
            )
            if board_service_id:
                if (
                    new_res
                    or proposed_reservation.board_service_id.id != board_service_id
                ):
                    vals.update({"board_service_id": board_service_id})
            if info_reservation.preferredRoomId:
                if (
                    new_res
                    or proposed_reservation.preferred_room_id.id
                    != info_reservation.preferredRoomId
                ):
                    vals.update({"preferred_room_id": info_reservation.preferredRoomId})
            if info_reservation.partnerRequests:
                if (
                    new_res
                    or proposed_reservation.partner_requests
                    != info_reservation.partnerRequests
                ):
                    vals.update({"partner_requests": info_reservation.partnerRequests})
            # The guest of each reservation can differ from the folio holder
            # (e.g. company folios with the occupant name sent per reservation)
            if info_reservation.partnerName:
                if (
                    new_res
                    or proposed_reservation.partner_name != info_reservation.partnerName
                ):
                    vals.update({"partner_name": info_reservation.partnerName})
            if info_reservation.partnerEmail:
                if (
                    new_res
                    or proposed_reservation.email != info_reservation.partnerEmail
                ):
                    vals.update({"email": info_reservation.partnerEmail})
            if info_reservation.partnerPhone:
                if (
                    new_res
                    or proposed_reservation.mobile != info_reservation.partnerPhone
                ):
                    vals.update({"mobile": info_reservation.partnerPhone})
            if info_reservation.adults:
                if new_res or proposed_reservation.adults != info_reservation.adults:
                    vals.update({"adults": info_reservation.adults})
            if info_reservation.children:
                if (
                    new_res
                    or proposed_reservation.children != info_reservation.children
                ):
                    vals.update({"children": info_reservation.children})
            if new_res or (
                info_reservation.stateCode != proposed_reservation.state
                and proposed_reservation.state in ["draft", "confirm"]
            ):
                vals.update({"state": info_reservation.stateCode})
            if info_reservation.reservationLines and (
                new_res or proposed_reservation.state in ["draft", "confirm"]
            ):
                # The service price is included in day price
                # when it is a board service (external api)
                board_day_prices = {}
                if external_app:
                    # if proposed reservation and not board_service_id in vals,
                    # get board_day_price from the already-billed board services
                    # of the proposed reservation (same value for every day).
                    if proposed_reservation and not vals.get("board_service_id"):
                        avg = sum(
                            proposed_reservation.service_ids.filtered(
                                lambda s: s.is_board_service
                            ).mapped("price_total")
                        ) / (
                            (
                                proposed_reservation.checkout
                                - proposed_reservation.checkin
                            ).days
                            or 1
                        )
                        for rline in info_reservation.reservationLines:
                            board_day_prices[rline.date] = avg
                    else:
                        board = (
                            self.env["product.template"]
                            .sudo()
                            .browse(
                                self.get_board_service_id(
                                    pms_property_id=folio.pms_property_id.id,
                                    board_service_id=info_reservation.boardServiceId,
                                    pricelist_id=reservation_pricelist_id,
                                )
                            )
                        )
                        if board:
                            pms_api_check_access(user=self.env.user, records=board)
                            pricelist = (
                                self.env["product.pricelist"]
                                .sudo()
                                .browse(reservation_pricelist_id)
                                if reservation_pricelist_id
                                else folio.pricelist_id
                            )
                            for rline in info_reservation.reservationLines:
                                board_day_prices[
                                    rline.date
                                ] = board._get_billed_day_price(
                                    pricelist=pricelist,
                                    consumption_date=rline.date,
                                    pms_property_id=folio.pms_property_id.id,
                                    adults=info_reservation.adults,
                                    children=info_reservation.children,
                                    partner_id=folio.partner_id.id
                                    if folio.partner_id
                                    else False,
                                    fiscal_position=folio.fiscal_position_id,
                                    company=folio.company_id,
                                )
                reservation_lines_cmds = self.wrapper_reservation_lines(
                    reservation=info_reservation,
                    board_day_prices=board_day_prices,
                    pms_property_id=folio.pms_property_id.id,
                    proposed_reservation=proposed_reservation,
                    commission_percent_to_deduct=commision_percent_to_deduct,
                )
                if reservation_lines_cmds:
                    vals.update({"reservation_line_ids": reservation_lines_cmds})
            if info_reservation.services:
                reservation_services_cmds = self.wrapper_reservation_services(
                    info_services=info_reservation.services,
                    services=proposed_reservation.service_ids
                    if proposed_reservation
                    else False,
                )
                if reservation_services_cmds:
                    vals.update({"service_ids": reservation_services_cmds})
            if not vals:
                cmds.append((4, proposed_reservation.id))
            elif new_res:
                cmds.append((0, False, vals))
            else:
                cmds.append((1, proposed_reservation.id, vals))
        return cmds

    def wrapper_reservation_lines(
        self,
        reservation,
        board_day_prices=None,
        pms_property_id=None,
        proposed_reservation=False,
        commission_percent_to_deduct=0,
    ):
        board_day_prices = board_day_prices or {}
        cmds = []
        for line in reservation.reservationLines:
            board_day_price = board_day_prices.get(line.date, 0)
            pms_property = self.env["pms.property"].sudo().browse(pms_property_id)
            if proposed_reservation:
                # Not is necesay check new dates, becouse a if the dates change,
                # the reservation is new
                proposed_line = proposed_reservation.reservation_line_ids.filtered(
                    lambda res_line, _line=line: res_line.date
                    == datetime.strptime(_line.date, "%Y-%m-%d").date()
                )
                if pms_property.channel_currency_id:
                    line.price = line.price / pms_property.channel_currency_id.rate
                line.price -= commission_percent_to_deduct * proposed_line.price / 100
                if proposed_line:
                    vals = {}
                    if round(proposed_line.price, 2) != round(
                        line.price - board_day_price, 2
                    ):
                        vals.update({"price": line.price - board_day_price})
                    if round(proposed_line.discount, 2) != round(line.discount or 0, 2):
                        vals.update({"discount": line.discount or 0})
                    if vals:
                        cmds.append((1, proposed_line.id, vals))
                else:
                    cmds.append(
                        (
                            0,
                            False,
                            {
                                "date": line.date,
                                "price": line.price - board_day_price,
                                "discount": line.discount or 0,
                            },
                        )
                    )
            else:
                if pms_property.channel_currency_id:
                    line.price = line.price / pms_property.channel_currency_id.rate
                cmds.append(
                    (
                        0,
                        False,
                        {
                            "date": line.date,
                            "price": line.price - board_day_price,
                            "discount": line.discount or 0,
                        },
                    )
                )
        return cmds

    def wrapper_reservation_services(self, info_services, services=False):
        cmds = []
        for info_service in info_services:
            service_id = False
            if services:
                matched = services.filtered(
                    lambda s, _is=info_service: s.product_id.id == _is.productId
                )
                if matched:
                    service_id = matched[0]
                    services -= service_id

            if service_id:
                vals = {}
                if service_id.product_qty != info_service.quantity:
                    vals["product_qty"] = info_service.quantity
                if service_id.discount != (info_service.discount or 0):
                    vals["discount"] = info_service.discount or 0
                if vals:
                    cmds.append((1, service_id.id, vals))
                else:
                    cmds.append((4, service_id.id))
            else:
                cmds.append(
                    (
                        0,
                        False,
                        {
                            "product_id": info_service.productId,
                            "product_qty": info_service.quantity,
                            "discount": info_service.discount or 0,
                        },
                    )
                )
        return cmds

    def force_api_update_avail(
        self, pms_property_id, room_type_ids, date_from, date_to
    ):
        """
        This method is used to force the update of the availability
        of the given room types in the given dates
        It is used to override potential availability changes on the channel
        made unilaterally,
        for example, upon entering or canceling a reservation.
        """
        api_clients = (
            self.env["res.users"]
            .sudo()
            .search(
                [
                    ("pms_api_client", "=", True),
                    ("pms_property_ids", "in", pms_property_id),
                ]
            )
        )
        if not room_type_ids or not api_clients:
            return False
        # Flush pending recomputes (pms.availability.real_avail and the related
        # pms.availability.plan.rule.plan_avail) before pushing. Without this,
        # a folio POST/PUT can export stale avail values from the same
        # transaction that just created/modified reservation lines, and the
        # bad value gets persisted in the stored compute field — observed
        # cause of the Galería Coruña overbooking (ADG0006249, 25/02/2026).
        self.env.flush_all()
        for room_type_id in room_type_ids:
            pms_property = self.env["pms.property"].sudo().browse(pms_property_id)
            pms_api_check_access(user=self.env.user, records=pms_property)
            self.env["pms.property"].sudo().pms_api_push_batch(
                call_type="availability",  # 'availability', 'prices', 'restrictions'
                date_from=date_from.strftime("%Y-%m-%d"),  # 'YYYY-MM-DD'
                date_to=date_to.strftime("%Y-%m-%d"),  # 'YYYY-MM-DD'
                filter_room_type_id=room_type_id,
                pms_property_codes=[pms_property.pms_property_code],
            )

    # INTERNAL METHODS FOR PUBLIC ENDPOINT
    def _get_folio_or_404(self, folio_id):
        folio_record = self.env["pms.folio"].sudo().browse(folio_id)
        if not folio_record.exists():
            raise MissingError(_("Folio not found"))
        return folio_record

    def _check_folio_access(self, folio_record, token):
        try:
            CustomerPortal._document_check_access(
                self, "pms.folio", folio_record.id, access_token=token
            )
        except AccessError:
            raise MissingError(_("Folio not found")) from None

    def _hide_public_payment_link(self, folio_record, amount=False):
        """Agency guests do not pay the hotel: no link on the public page.

        Staff calls pass an explicit amount and keep their link, so extras
        can still be charged. The BookAI flag is read with getattr because
        pms_api_rest does not depend on the module that defines it.
        """
        agency = folio_record.sudo().agency_id
        if amount or not agency:
            return False
        return bool(
            agency.exclude_public_payment_link
            or getattr(agency, "bookai_exclude_payment_reminders", False)
        )

    def _generate_payment_link(self, folio_record, amount=False):
        vals = dict()
        if self._hide_public_payment_link(folio_record, amount):
            return ""
        # if not provider configured, return ""
        providers = (
            self.env["payment.provider"]
            .sudo()
            .search(
                [
                    ("state", "=", "enabled"),
                    ("company_id", "=", folio_record.company_id.id),
                    "|",
                    ("pms_property_ids", "=", folio_record.pms_property_id.id),
                    ("pms_property_ids", "=", False),
                ],
            )
        )
        if not providers:
            return ""
        if amount:
            vals["amount"] = amount
        wizard_payment_link = (
            self.env["payment.link.wizard"]
            .with_context(
                active_id=folio_record.id,
                active_model="pms.folio",
            )
            .sudo()
            .create(vals)
        )
        wizard_payment_link._compute_link()
        return wizard_payment_link.link

    def _guest_label_use_room(self):
        """Whether guest-facing labels must name the room instead of its type.

        Per-database switch: this filesystem is shared by every tenant, so the
        behaviour cannot be keyed on the database name. Absent row == off.
        """
        param = (
            self.env["ir.config_parameter"]
            .sudo()
            .get_param("roomdoo.guest_label_use_room")
        )
        return param in ("1", "True", "true", "yes", "on")

    def _guest_room_label(self, reservation):
        """Room label for the guest: the assigned room, not the type sold.

        Read off the nights, not from reservation.rooms: preferred_room_id is
        only refreshed when every night of the stay is present
        (pms.reservation._compute_splitted), so it still holds the previous
        room while a modification is half applied.
        """
        if not self._guest_label_use_room():
            return reservation.room_type_id.name
        rooms = ", ".join(reservation.reservation_line_ids.mapped("room_id.name"))
        return rooms or reservation.room_type_id.name

    def _get_folio_reservations(self, folio_record):
        reservations = []
        for reservation in sorted(
            folio_record.reservation_ids.filtered(
                lambda x: x.state != "cancel" and x.overnight_room
            ),
            key=lambda r: r.folio_sequence,
        ):
            reservation_checkin_partner_names = [
                checkin_partner.firstname
                for checkin_partner in reservation.checkin_partner_ids
                if checkin_partner.state in ["precheckin", "onboard", "done"]
            ]
            # Once, not once per use: the first call mints and writes the
            # token when the reservation has none.
            reservation_access_token = self._get_reservation_access_token(reservation)
            reservations.append(
                self.env.datamodels["pms.reservation.public.info"](
                    id=reservation.id,
                    roomTypeName=self._guest_room_label(reservation),
                    checkinNamesCompleted=reservation_checkin_partner_names,
                    accessToken=reservation_access_token,
                    shareUrl=precheckin_share_url(
                        self.env,
                        "precheckin-reservation",
                        reservation.id,
                        reservation_access_token,
                        lang=folio_record.lang,
                    ),
                    nights=reservation.nights,
                    checkin=datetime.combine(
                        reservation.checkin, datetime.min.time()
                    ).isoformat(),
                    checkout=datetime.combine(
                        reservation.checkout, datetime.min.time()
                    ).isoformat(),
                    adults=reservation.adults,
                    children=reservation.children,
                    folio_sequence=reservation.folio_sequence,
                )
            )
        return reservations

    def _get_reservation_access_token(self, reservation):
        if not reservation.access_token:
            reservation.access_token = reservation._portal_ensure_token()
        return reservation.access_token

    def _build_room_types_description(self, folio_record):
        room_type_counts = {}
        reservations = folio_record.reservation_ids.filtered(
            lambda x: x.state != "cancel"
        )
        if self._guest_label_use_room():
            names = [self._guest_room_label(r) for r in reservations]
        else:
            names = reservations.mapped("room_type_id.name")
        for name in names:
            room_type_counts[name] = room_type_counts.get(name, 0) + 1

        return ", ".join(f"{count} {name}" for name, count in room_type_counts.items())

    def _get_folio_portal_link(self, folio_record):
        return (
            self.env["ir.config_parameter"].sudo().get_param("web.base.url")
            + folio_record.get_portal_url()
            if folio_record.get_portal_url()
            else ""
        )

    def _get_folio_checkin_names_completed(self, folio_record):
        return [
            checkin_partner.firstname
            for reservation in folio_record.reservation_ids
            for checkin_partner in reservation.checkin_partner_ids
            if checkin_partner.state in ["precheckin", "onboard", "done"]
        ]

    # PUBLIC ENDPOINTS
    @restapi.method(
        [
            (
                "/<int:folio_id>/precheckin/<string:token>",
                "GET",
            )
        ],
        output_param=Datamodel("pms.folio.public.info", is_list=False),
        auth="public",
    )
    def get_folio_public_info(self, folio_id, token):
        folio_record = self._get_folio_or_404(folio_id)
        # check if the folio is accessible with the provided token
        if not token:
            raise MissingError(_("Access token is required"))
        if not folio_record.access_token or folio_record.access_token != token:
            raise MissingError(_("Invalid or expired access token"))
        self._check_folio_access(folio_record, token)
        folio_payment_link = self._generate_payment_link(folio_record)
        reservations = self._get_folio_reservations(folio_record)
        pms_property_name = folio_record.pms_property_id.name
        # An empty field reads as False, which the String fields of the answer
        # reject, failing the whole page
        pms_property_street = folio_record.pms_property_id.street or ""
        pms_property_city = folio_record.pms_property_id.city or ""
        pms_property_state = (
            folio_record.pms_property_id.state_id.name
            if folio_record.pms_property_id.state_id
            else ""
        )
        pms_property_zip = folio_record.pms_property_id.zip or ""
        pms_property_image = url_image_pms_api_rest(
            "pms.property",
            folio_record.pms_property_id.id,
            "hotel_image_pms_api_rest",
        )

        if self._check_room_addresses(folio_record):
            reservation = self.env["pms.reservation"].sudo().browse(reservations[0].id)
            pms_property_name = reservation.preferred_room_id.name
            pms_property_street = reservation.preferred_room_id.street or ""
            pms_property_city = reservation.preferred_room_id.city or ""
            pms_property_state = (
                reservation.preferred_room_id.state_id.name
                if reservation.preferred_room_id.state_id
                else ""
            )
            pms_property_zip = reservation.preferred_room_id.zip or ""
            if reservation.preferred_room_id.image_1920:
                pms_room_image = url_image_pms_api_rest(
                    "pms.room",
                    reservation.preferred_room_id.id,
                    "image_1920",
                )
                if pms_room_image != "":
                    pms_property_image = pms_room_image

        folio_room_types_description_result = self._build_room_types_description(
            folio_record
        )
        folio_portal_link = self._get_folio_portal_link(folio_record)
        ine_category = folio_record.pms_property_id._get_api_ine_category()

        return self.env.datamodels["pms.folio.public.info"](
            pmsPropertyName=pms_property_name,
            pmsPropertyStreet=pms_property_street,
            pmsPropertyCity=pms_property_city,
            pmsPropertyState=pms_property_state,
            pmsPropertyPhoneNumber=folio_record.pms_property_id.phone or "",
            pmsPropertyLogo=url_image_pms_api_rest(
                "pms.property", folio_record.pms_property_id.id, "logo"
            ),
            pmsPropertyImage=pms_property_image,
            pmsPropertyIsOCRAvailable=bool(
                folio_record.pms_property_id.ocr_checkin_supplier
            ),
            pmsPropertyPrivacyPolicy=folio_record.pms_property_id.privacy_policy or "",
            pmsPropertyZip=pms_property_zip,
            pmsPropertyIneCategory=ine_category,
            folioPartnerName=folio_record.partner_name or "",
            folioReference=folio_record.name,
            folioRoomTypesDescription=folio_room_types_description_result.rstrip(", "),
            folioPendingAmount=folio_record.pending_amount,
            folioPaymentLink=folio_payment_link if folio_payment_link else "",
            folioPortalLink=folio_portal_link,
            shareUrl=precheckin_share_url(
                self.env,
                "precheckin",
                folio_record.id,
                token,
                lang=folio_record.lang,
            ),
            folioNumCheckins=sum(
                len(r.checkin_partner_ids) for r in folio_record.reservation_ids
            ),
            folioCheckinNamesCompleted=self._get_folio_checkin_names_completed(
                folio_record
            ),
            reservations=reservations,
        )

    def _check_room_addresses(self, folio_record):
        first_room = folio_record.reservation_ids[0].preferred_room_id

        is_all_rooms_same_addr = all(
            room.preferred_room_id.address_is_independent
            and room.preferred_room_id.street == first_room.street
            and room.preferred_room_id.city == first_room.city
            and room.preferred_room_id.state_id == first_room.state_id
            and room.preferred_room_id.zip == first_room.zip
            and (
                room.preferred_room_id.street != folio_record.pms_property_id.street
                or room.preferred_room_id.city != folio_record.pms_property_id.city
                or room.preferred_room_id.state_id
                != folio_record.pms_property_id.state_id
                or room.preferred_room_id.zip != folio_record.pms_property_id.zip
            )
            for room in folio_record.reservation_ids
        )

        is_room_property_same_addr = (
            first_room.street == folio_record.pms_property_id.street
            and first_room.city == folio_record.pms_property_id.city
            and first_room.state_id == folio_record.pms_property_id.state_id
            and first_room.zip == folio_record.pms_property_id.zip
        )

        return is_all_rooms_same_addr and not is_room_property_same_addr

    @restapi.method(
        [
            (
                [
                    "/<int:folio_id>/payment-link",
                ],
                "GET",
            )
        ],
        input_param=Datamodel("pms.folio.payment.link.search.param", is_list=False),
        output_param=Datamodel("pms.folio.payment.link.info", is_list=False),
        auth="jwt_api_pms",
    )
    def get_folio_payment_link(self, folio_id, folio_payment_link_search_param):
        folio = self.env["pms.folio"].sudo().browse(folio_id)
        if not folio.exists():
            raise MissingError(_("Folio not found"))
        pms_api_check_access(user=self.env.user, records=folio)
        payment_link = self._generate_payment_link(
            folio, folio_payment_link_search_param.amount
        )
        PmsFolioPaymentLinkInfo = self.env.datamodels["pms.folio.payment.link.info"]
        return PmsFolioPaymentLinkInfo(
            paymentLink=payment_link,
        )

    def adjust_board_services_input(self, pms_folio_info):
        # service datamodel
        PmsServiceInfo = self.env.datamodels["pms.service.info"]

        # add service to reservations which have boardServiceId and not services
        # with field isBoardService = True
        if pms_folio_info.reservations:
            for reservation in pms_folio_info.reservations:
                res_has_bs = False
                if (
                    reservation.boardServiceId is not None
                    and reservation.boardServiceId != 0
                    and reservation.services is not None
                ):
                    for service in reservation.services:
                        if service.isBoardService:
                            res_has_bs = True
                            break
                if (
                    reservation.boardServiceId is not None
                    and reservation.boardServiceId != 0
                    and not res_has_bs
                ):
                    board_service_record = self.env["product.template"].search(
                        [
                            ("id", "=", reservation.boardServiceId),
                            ("is_board_service", "=", True),
                        ]
                    )
                    if not board_service_record:
                        raise MissingError(_("Board Service not found"))
                    reservation_record = self.env["pms.reservation"].browse(
                        reservation.id or []
                    )
                    adults = (
                        reservation.adults
                        if reservation.adults is not None
                        else reservation_record.adults
                    )
                    children = (
                        reservation.children
                        if reservation.children is not None
                        else reservation_record.children
                    )
                    if reservation.services is None:
                        reservation.services = []
                    for (
                        product,
                        _guest_type,
                    ) in board_service_record._get_board_service_products(
                        adults or 0, children or 0
                    ):
                        reservation.services.append(
                            PmsServiceInfo(
                                productId=product.id,
                                isBoardService=True,
                            )
                        )
        return pms_folio_info
