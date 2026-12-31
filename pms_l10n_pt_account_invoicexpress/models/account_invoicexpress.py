import json
import logging
import re

import requests

from odoo import _, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# Longest error detail shown to the user, in characters.
ERROR_DETAIL_LIMIT = 300
# requests and urllib3 put the full URL, query string included, in their
# exception messages: the API key travels in the query string.
API_KEY_RE = re.compile(r"(api_key=)[^&\s)'\"]+")
# Seconds to wait for a file published by InvoiceXpress (the PDF).
DOWNLOAD_TIMEOUT = 30


class InvoiceXpressNoAnswer(UserError):
    """No usable answer: InvoiceXpress may or may not have done what it was
    asked (timeout, connection lost, server error, unreadable answer)."""


class AccountInvoicexpress(models.AbstractModel):
    _inherit = "account.invoicexpress"

    def _get_config(self, company):
        # The credentials are restricted to administrators (see res.company):
        # read them as superuser so that any user allowed to post an invoice
        # can certify it.
        return super()._get_config(company.sudo())

    def _hide_api_key(self, text):
        return API_KEY_RE.sub(r"\1***", text or "")

    def _get_error_detail(self, response):
        """Short and readable detail of an error response, JSON or not."""
        try:
            data = response.json()
        except ValueError:
            data = None
        if data:
            detail = json.dumps(data, ensure_ascii=False)
        else:
            text = (response.text or "").strip()
            # An HTML error page from a proxy says nothing useful to the user.
            detail = "" if text.startswith("<") else " ".join(text.split())
        detail = self._hide_api_key(detail)
        if len(detail) > ERROR_DETAIL_LIMIT:
            detail = detail[:ERROR_DETAIL_LIMIT] + "..."
        return detail

    def _check_http_status(self, response):
        """Turn every error answer into a UserError the app can show.

        The original raises with ``response.json()``, which fails on the
        HTML pages of a 502 and ends in a server error instead of a message.
        """
        status = response.status_code
        if status in (200, 201):
            return
        detail = self._get_error_detail(response)
        if status == 429:
            raise UserError(
                _(
                    "InvoiceXpress received too many requests (the limit is 100 "
                    "per minute). Wait a minute and try again."
                )
            )
        if status >= 500:
            raise InvoiceXpressNoAnswer(
                _(
                    "InvoiceXpress is not available right now (HTTP %(status)s). "
                    "Try again in a few minutes.\n%(detail)s",
                    status=status,
                    detail=detail,
                )
            )
        raise UserError(
            _(
                "InvoiceXpress rejected the request (HTTP %(status)s "
                "%(reason)s):\n%(detail)s",
                status=status,
                reason=response.reason or "",
                detail=detail,
            )
        )

    def call(
        self,
        company,
        endpoint,
        verb="GET",
        headers=None,
        params=None,
        payload=None,
        raise_errors=True,
    ):
        """Call InvoiceXpress and turn network failures into a UserError.

        Callers that pass ``raise_errors=False`` only expect to handle an
        answer such as a 422 themselves: a 429 or a 5xx is always an error.
        """
        try:
            response = super().call(
                company,
                endpoint,
                verb=verb,
                headers=headers,
                params=params,
                payload=payload,
                raise_errors=False,
            )
        # The errors are raised "from None": the traceback of the original
        # exception, which the web client shows, carries the API key.
        except requests.exceptions.Timeout as error:
            _logger.warning(
                "InvoiceXpress timeout on %s %s: %s",
                verb,
                endpoint,
                self._hide_api_key(str(error)),
            )
            raise InvoiceXpressNoAnswer(
                _("InvoiceXpress did not answer in time. Try again in a few minutes.")
            ) from None
        except requests.exceptions.RequestException as error:
            message = self._hide_api_key(str(error))
            _logger.warning(
                "InvoiceXpress connection error on %s %s: %s", verb, endpoint, message
            )
            raise InvoiceXpressNoAnswer(
                _(
                    "Could not connect to InvoiceXpress: check the connection and "
                    "try again.\n%(detail)s",
                    detail=message[:ERROR_DETAIL_LIMIT],
                )
            ) from None
        except ValueError:
            # The original logs the body as JSON when it starts with "{".
            _logger.warning(
                "InvoiceXpress answer to %s %s could not be read", verb, endpoint
            )
            raise InvoiceXpressNoAnswer(
                _(
                    "InvoiceXpress sent an answer that could not be read. "
                    "Try again in a few minutes."
                )
            ) from None
        if response.status_code == 429 or response.status_code >= 500:
            self._check_http_status(response)
        if raise_errors:
            self._check_http_status(response)
        return response

    def _pms_ix_download(self, url):
        """Content of a file published by InvoiceXpress, such as a PDF.

        The URL is the one InvoiceXpress gives in its answer: it carries no
        API key, but it is not shown either.
        """
        try:
            response = requests.request("GET", url, timeout=DOWNLOAD_TIMEOUT)
        except requests.exceptions.RequestException as error:
            _logger.warning(
                "InvoiceXpress file download failed: %s",
                self._hide_api_key(str(error)),
            )
            response = None
        if (
            response is None
            or response.status_code != 200
            or not (response.content or b"").startswith(b"%PDF")
        ):
            raise UserError(
                _(
                    "The PDF of InvoiceXpress could not be downloaded. "
                    "Try again in a few minutes."
                )
            ) from None
        return response.content
