import json
import logging

import requests

from odoo import _, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

_SETUP_TIMEOUT = 30


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    # The ``pms_bookai.*`` keys are kept on purpose: the BookAI backend and the
    # instances of the PMS already use them.
    bookai_base_url = fields.Char(
        string="BooKAI Base URL",
        config_parameter="pms_bookai.api_endpoint",
        help="Base URL of the BooKAI service (e.g. https://bookai.example.com).",
    )
    bookai_bearer_token = fields.Char(
        string="BooKAI Bearer Token",
        config_parameter="pms_bookai.api_token",
        help="Authentication token used for all the calls to BooKAI.",
    )
    bookai_odoo_username = fields.Char(
        string="Odoo Username for BooKAI",
        config_parameter="pms_bookai.odoo_username",
        help="Odoo user that BooKAI will use to connect via SDK "
        "(e.g. bookai@instance.com).",
    )
    bookai_odoo_api_key = fields.Char(
        string="Odoo API Key for BooKAI",
        config_parameter="pms_bookai.odoo_api_key",
        help="API Key generated for the BooKAI user in Odoo "
        "(Preferences > API Keys).",
    )

    def action_bookai_setup(self):
        """Re-sync with BooKAI (uses the existing bearer token)."""
        self.ensure_one()
        icp = self.env["ir.config_parameter"].sudo()
        base_url = self.bookai_base_url or icp.get_param("pms_bookai.api_endpoint", "")
        token = self.bookai_bearer_token or icp.get_param("pms_bookai.api_token", "")
        if not base_url or not token:
            raise UserError(
                _(
                    "Please configure BooKAI Base URL and Bearer Token before "
                    "connecting."
                )
            )
        odoo_username = self.bookai_odoo_username or icp.get_param(
            "pms_bookai.odoo_username", ""
        )
        odoo_api_key = self.bookai_odoo_api_key or icp.get_param(
            "pms_bookai.odoo_api_key", ""
        )
        if not odoo_username or not odoo_api_key:
            raise UserError(
                _(
                    "Please configure Odoo Username and API Key for BooKAI "
                    "before connecting."
                )
            )
        payload = {
            "odoo_url": icp.get_param("web.base.url", ""),
            "odoo_db": self.env.cr.dbname,
            "odoo_username": odoo_username,
            "odoo_api_key": odoo_api_key,
        }
        url = base_url.rstrip("/") + "/api/v1/instances/setup"
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }
        try:
            resp = requests.post(
                url,
                data=json.dumps(payload),
                headers=headers,
                timeout=_SETUP_TIMEOUT,
            )
            resp.raise_for_status()
            data = resp.json()
        except requests.exceptions.ConnectionError as exc:
            raise UserError(
                _("Cannot connect to BooKAI at %(url)s", url=base_url)
            ) from exc
        except requests.exceptions.Timeout as exc:
            raise UserError(_("BooKAI setup timed out. Try again later.")) from exc
        except requests.exceptions.HTTPError as exc:
            raise UserError(
                _(
                    "BooKAI returned HTTP %(status)s: %(body)s",
                    status=exc.response.status_code,
                    body=exc.response.text[:500],
                )
            ) from exc
        except Exception as exc:
            raise UserError(
                _("BooKAI setup failed: %(error)s", error=str(exc))
            ) from exc

        self._reconnect_mcp_servers()
        return self._handle_setup_response(data)

    def _reconnect_mcp_servers(self):
        """Reconnect all active MCP servers after setup."""
        try:
            self.env["bookai.mcp.server"].action_health_check_all()
        except Exception:
            _logger.warning("MCP reconnect after setup failed", exc_info=True)

    def _handle_setup_response(self, data):
        status = data.get("status", "error")
        steps = data.get("steps", [])
        if status == "ok":
            parts = []
            for step in steps:
                if step.get("step") == "load_agents":
                    parts.append(
                        _(
                            "Agents loaded: %(count)s",
                            count=step.get("agents_loaded", 0),
                        )
                    )
            message = _("BooKAI setup completed successfully.")
            if parts:
                message += "\n" + "\n".join(parts)
            return self._show_notification(_("Success"), message, "success")
        if status == "partial":
            failed = [s for s in steps if s.get("status") != "ok"]
            details = "\n".join(
                f"- {s.get('step')}: {s.get('detail', 'failed')}" for s in failed
            )
            return self._show_notification(
                _("Partial Setup"),
                _("Some steps failed:\n%(details)s", details=details),
                "warning",
            )
        raise UserError(
            _(
                "BooKAI setup failed: %(error)s",
                error=data.get("detail", "Unknown error"),
            )
        )

    @staticmethod
    def _show_notification(title, message, notification_type):
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": title,
                "message": message,
                "type": notification_type,
                "sticky": True,
            },
        }
