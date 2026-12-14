import json
import logging
from functools import partial

import requests

from odoo import api, models

_logger = logging.getLogger(__name__)

_WEBHOOK_TIMEOUT = 5
# Webhooks wait for the commit in the cursor's postcommit queue, under this key.
_PENDING_KEY = "bookai_core.webhooks"
# Keys that name the record of a payload, the model's own key first.
_REF_KEYS = (
    "id",
    "agent_id",
    "doc_id",
    "tool_id",
    "server_id",
    "llm_account_id",
    "property_id",
    "wa_phone_id",
    "wa_account_id",
)


def _payload_ref(payload):
    """What identifies the record a payload is about."""
    for key in _REF_KEYS:
        if payload.get(key) is not None:
            return key, payload[key]
    return json.dumps(payload, sort_keys=True, default=str)


def _send_pending(pending):
    """Post the webhooks waiting in ``pending`` and empty it."""
    items = list(pending.values())
    pending.clear()
    for model_name, url, headers, body in items:
        try:
            requests.post(url, data=body, headers=headers, timeout=_WEBHOOK_TIMEOUT)
        except Exception:
            _logger.warning(
                "BooKAI webhook failed (%s): %s", model_name, url, exc_info=True
            )


class BookaiWebhookMixin(models.AbstractModel):
    """Mixin that centralises fire-and-forget webhook calls to BooKAI.

    Inheriting models must set two class attributes:

        _bookai_webhook_path  – e.g. "/webhooks/agent-updated"
        _bookai_webhook_event – e.g. "agent_updated"

    and implement:

        _bookai_webhook_payload(self)
            → list of dicts (one per record in *self*), each dict is the
              body sent to BooKAI (without ``type`` / ``action`` keys).

    Optionally override ``_bookai_webhook_skip_fields`` (set of field
    names) to suppress upsert webhooks when *only* those fields change
    in ``write()``.
    """

    _name = "bookai.webhook.mixin"
    _description = "BooKAI Webhook Mixin"

    _bookai_webhook_path = ""
    _bookai_webhook_event = ""
    _bookai_webhook_skip_fields = set()

    # ------------------------------------------------------------------
    # Config helper
    # ------------------------------------------------------------------
    def _get_bookai_config(self):
        icp = self.env["ir.config_parameter"].sudo()
        base_url = icp.get_param("pms_bookai.api_endpoint", "")
        token = icp.get_param("pms_bookai.api_token", "")
        return base_url, token

    # ------------------------------------------------------------------
    # Payload (to be overridden)
    # ------------------------------------------------------------------
    def _bookai_webhook_payload(self):
        """Return a list of payload dicts, one per record in *self*."""
        return [{"id": rec.id} for rec in self]

    # ------------------------------------------------------------------
    # Public helpers called from create / write / unlink
    # ------------------------------------------------------------------
    def _notify_bookai_webhook(self, action):
        """Send one webhook per record for *action* ('upsert' / 'delete')."""
        base_url, token = self._get_bookai_config()
        if not base_url or not token:
            return
        url = base_url.rstrip("/") + self._bookai_webhook_path
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }
        payloads = self._bookai_webhook_payload()
        for payload in payloads:
            payload["type"] = self._bookai_webhook_event
            payload["action"] = action
            self._bookai_queue_webhook(url, headers, payload)

    def _notify_bookai_webhook_delete(self, webhook_data):
        """Send delete webhooks from pre-captured data (list of dicts)."""
        base_url, token = self._get_bookai_config()
        if not base_url or not token:
            return
        url = base_url.rstrip("/") + self._bookai_webhook_path
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }
        for data in webhook_data:
            data["type"] = self._bookai_webhook_event
            data["action"] = "delete"
            self._bookai_queue_webhook(url, headers, data)

    # ------------------------------------------------------------------
    # Sending after the commit
    # ------------------------------------------------------------------
    def _bookai_queue_webhook(self, url, headers, payload):
        """Send ``payload`` once the transaction is committed.

        The backend reads Odoo again when it gets a webhook: sent before the
        commit, it would read the old values and keep them until the next
        change. A transaction that is rolled back sends nothing, and several
        changes of one record in a transaction send its last payload once.
        """
        postcommit = self.env.cr.postcommit
        pending = postcommit.data.get(_PENDING_KEY)
        if pending is None:
            pending = postcommit.data[_PENDING_KEY] = {}
            postcommit.add(partial(_send_pending, pending))
        key = (url, payload.get("type"), payload.get("action"), _payload_ref(payload))
        # Re-inserted so that the record is sent in the order of its last change.
        pending.pop(key, None)
        pending[key] = (self._name, url, headers, json.dumps(payload))

    @api.model
    def _bookai_flush_webhooks(self):
        """Send now the webhooks waiting for the commit (tests, scripts)."""
        pending = self.env.cr.postcommit.data.pop(_PENDING_KEY, None)
        if pending:
            _send_pending(pending)

    # ------------------------------------------------------------------
    # Low-level POST (fire-and-forget), right away
    # ------------------------------------------------------------------
    def _bookai_post_webhook(self, url, headers, payload):
        try:
            requests.post(
                url,
                data=json.dumps(payload),
                headers=headers,
                timeout=_WEBHOOK_TIMEOUT,
            )
        except Exception:
            _logger.warning(
                "BooKAI webhook failed (%s): %s",
                self._name,
                url,
                exc_info=True,
            )
