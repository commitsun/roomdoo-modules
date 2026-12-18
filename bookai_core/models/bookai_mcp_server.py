import json
import logging
import threading

import requests

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

_REQUEST_TIMEOUT = 30
# Seconds a whole call to BooKAI may take, whatever it is waiting for.
_TOTAL_TIMEOUT = 45


def _call_with_deadline(func, deadline=None):
    """Run ``func`` in a thread and stop waiting for it after ``deadline`` s.

    The timeout of ``requests`` is per socket operation: it bounds neither the
    whole call nor what happens around the socket (name resolution, a lock
    inside the HTTP stack). A call that never came back kept a cron worker,
    with its transaction open, until Odoo killed it hours later. Whoever
    calls gets ``requests.exceptions.Timeout`` at the deadline; the thread is
    a daemon and is left behind. ``func`` must not use the ORM nor the cursor.
    """
    deadline = _TOTAL_TIMEOUT if deadline is None else deadline
    box = {}

    def run():
        try:
            box["result"] = func()
        except BaseException as exc:  # noqa: B902 handed to the caller below
            box["error"] = exc

    thread = threading.Thread(target=run, name="bookai-http", daemon=True)
    thread.start()
    thread.join(deadline)
    if thread.is_alive():
        raise requests.exceptions.Timeout(
            "No answer from BooKAI in %s seconds" % deadline
        )
    if "error" in box:
        raise box["error"]
    return box["result"]


class BookaiMcpServer(models.Model):
    _name = "bookai.mcp.server"
    _inherit = ["bookai.webhook.mixin"]
    _description = "BooKAI MCP Server"
    _order = "name, id"

    _bookai_webhook_path = "/webhooks/mcp-server-updated"
    _bookai_webhook_event = "mcp_server_updated"
    _bookai_webhook_skip_fields = {
        "connection_status",
        "status_message",
        "last_discovery_at",
    }

    name = fields.Char(required=True)
    transport_type = fields.Selection(
        [
            ("stdio", "Local (stdio)"),
            ("http", "Remote (HTTP)"),
        ],
        required=True,
        default="stdio",
    )
    active = fields.Boolean(default=True)
    notes = fields.Text()
    last_discovery_at = fields.Datetime(readonly=True)

    # stdio transport
    command = fields.Char(
        help='Executable: "npx", "uvx", "python", etc.',
    )
    args = fields.Char(
        help="Arguments, e.g. " '"@anthropic/mcp-server-brave-search".',
    )
    env_vars = fields.Text(
        help='JSON: {"BRAVE_API_KEY": "xxx", "...": "..."}',
    )

    # http transport
    url = fields.Char(string="Server URL")
    api_key = fields.Char(string="API Key")
    auth_type = fields.Selection(
        [
            ("bearer", "Bearer Token"),
            ("none", "None"),
        ],
        default="bearer",
    )

    # Connection status (readonly, from BooKAI)
    connection_status = fields.Selection(
        [
            ("disconnected", "Disconnected"),
            ("connected", "Connected"),
            ("error", "Error"),
        ],
        default="disconnected",
        readonly=True,
    )
    status_message = fields.Char(readonly=True)

    # Tools
    tool_ids = fields.One2many(
        "bookai.tool",
        "mcp_server_id",
        string="Tools",
    )

    # -----------------------------------------------------------------
    # Helpers
    # -----------------------------------------------------------------

    def _reload_with_notification(self, title, message, ntype="success"):
        """Return action that reloads the form and shows a notification."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "current",
            "context": {
                "notification": {
                    "title": title,
                    "message": message,
                    "type": ntype,
                },
            },
        }

    def _bookai_request(self, method, path, payload=None):
        if method not in ("get", "post", "patch", "put", "delete"):
            raise ValueError(f"Invalid HTTP method: {method}")
        base_url, token = self._get_bookai_config()
        if not base_url or not token:
            raise UserError(
                _("Configure BooKAI Base URL and Bearer Token in Settings first.")
            )
        url = base_url.rstrip("/") + path
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }

        def call():
            resp = getattr(requests, method)(
                url,
                data=json.dumps(payload or {}),
                headers=headers,
                timeout=_REQUEST_TIMEOUT,
            )
            resp.raise_for_status()
            return resp.json()

        try:
            return _call_with_deadline(call)
        except requests.exceptions.ConnectionError as exc:
            raise UserError(_("Cannot connect to BooKAI.")) from exc
        except requests.exceptions.Timeout as exc:
            raise UserError(_("BooKAI request timed out.")) from exc
        except requests.exceptions.HTTPError as exc:
            raise UserError(
                _(
                    "BooKAI returned HTTP %(status)s: %(body)s",
                    status=exc.response.status_code,
                    body=exc.response.text[:500],
                )
            ) from exc

    def _build_server_payload(self):
        self.ensure_one()
        payload = {
            "server_id": self.id,
            "name": self.name,
            "transport_type": self.transport_type,
        }
        if self.transport_type == "stdio":
            payload["command"] = self.command or ""
            payload["args"] = self.args or ""
            env = {}
            if self.env_vars:
                try:
                    env = json.loads(self.env_vars)
                except (json.JSONDecodeError, TypeError):
                    _logger.warning(
                        "MCP server %s: env_vars is not valid JSON; ignored.",
                        self.name,
                    )
            payload["env_vars"] = env
        else:
            payload["url"] = self.url or ""
            payload["api_key"] = self.api_key or ""
            payload["auth_type"] = self.auth_type or "bearer"
        return payload

    # -----------------------------------------------------------------
    # Actions
    # -----------------------------------------------------------------

    def action_discover_tools(self):
        """Ask BooKAI to connect to the MCP server and discover tools."""
        self.ensure_one()
        payload = self._build_server_payload()
        data = self._bookai_request(
            "post",
            f"/api/v1/mcp/servers/{self.id}/discover",
            payload,
        )

        remote_tools = data.get("tools", [])
        remote_names = set()
        created = 0
        updated = 0
        Tool = self.env["bookai.tool"]

        for tool_data in remote_tools:
            tool_name = tool_data.get("name", "")
            if not tool_name:
                continue
            remote_names.add(tool_name)
            existing = Tool.search(
                [
                    ("mcp_server_id", "=", self.id),
                    ("mcp_tool_name", "=", tool_name),
                ],
                limit=1,
            )
            schema = tool_data.get("inputSchema") or {}
            vals = {
                "description": tool_data.get("description", ""),
                "input_schema": json.dumps(schema),
            }
            # A tool that takes ``confirm`` is a two-step tool: it previews
            # and, once confirmed, writes. Left as "none" BooKAI would run it
            # as a read: no proposal in shadow, no approval asked to anybody.
            # So it is at least sensitive; what a person raised stays.
            two_step = "confirm" in (schema.get("properties") or {})
            if existing:
                if two_step and existing.action_sensitivity in (False, "none"):
                    vals["action_sensitivity"] = "sensitive"
                existing.write(vals)
                updated += 1
            else:
                vals.update(
                    {
                        "name": tool_name,
                        "tool_type": "mcp",
                        "mcp_server_id": self.id,
                        "mcp_tool_name": tool_name,
                        "active": True,
                    }
                )
                if two_step:
                    vals["action_sensitivity"] = "sensitive"
                Tool.create(vals)
                created += 1

        # Archive stale tools
        archived = 0
        stale = Tool.search(
            [
                ("mcp_server_id", "=", self.id),
                ("mcp_tool_name", "not in", list(remote_names)),
                ("active", "=", True),
            ]
        )
        if stale:
            stale.write({"active": False})
            archived = len(stale)

        # Update status
        self.write(
            {
                "last_discovery_at": fields.Datetime.now(),
                "connection_status": "connected",
                "status_message": "",
            }
        )

        return self._reload_with_notification(
            _("MCP Discovery Complete"),
            _(
                "%(created)d tools created, %(updated)d updated, "
                "%(archived)d archived.",
                created=created,
                updated=updated,
                archived=archived,
            ),
        )

    def action_connect(self):
        """Ask BooKAI to start/connect the MCP server."""
        self.ensure_one()
        payload = self._build_server_payload()
        data = self._bookai_request(
            "post",
            f"/api/v1/mcp/servers/{self.id}/connect",
            payload,
        )
        status = data.get("status", "error")
        self.write(
            {
                "connection_status": ("connected" if status == "ok" else "error"),
                "status_message": data.get("message", ""),
            }
        )
        ntype = "success" if status == "ok" else "danger"
        return self._reload_with_notification(
            self.name,
            data.get("message", status),
            ntype,
        )

    def action_disconnect(self):
        """Ask BooKAI to stop the MCP server."""
        self.ensure_one()
        self._bookai_request(
            "post",
            f"/api/v1/mcp/servers/{self.id}/disconnect",
        )
        self.write(
            {
                "connection_status": "disconnected",
                "status_message": "",
            }
        )
        return self._reload_with_notification(self.name, _("Disconnected."), "info")

    def action_check_status(self):
        """Check health of this MCP server via BooKAI."""
        self.ensure_one()
        try:
            data = self._bookai_request(
                "get",
                f"/api/v1/mcp/servers/{self.id}/status",
            )
        except UserError:
            self.write(
                {
                    "connection_status": "error",
                    "status_message": "BooKAI unreachable",
                }
            )
            return self._reload_with_notification(
                self.name, _("BooKAI unreachable"), "danger"
            )
        connected = data.get("connected", False)
        self.write(
            {
                "connection_status": ("connected" if connected else "disconnected"),
                "status_message": data.get("message", ""),
            }
        )
        if not connected:
            return self._reload_with_notification(
                self.name, _("Server disconnected"), "warning"
            )
        return self._reload_with_notification(
            self.name, _("Server connected"), "success"
        )

    @api.model
    def action_health_check_all(self):
        """Cron: check the active MCP servers and reconnect those that are down.

        Every call to BooKAI is made before the first write, and each one has
        a deadline: the transaction of the cron holds no lock while it waits,
        and cannot wait for ever.
        """
        servers = self.search([("active", "=", True)])
        if not servers:
            # Nothing to check: an instance without MCP servers does not call
            return
        icp = self.env["ir.config_parameter"].sudo()
        base_url = icp.get_param("pms_bookai.api_endpoint", "")
        token = icp.get_param("pms_bookai.api_token", "")
        if not base_url or not token:
            return
        url = base_url.rstrip("/") + "/api/v1/mcp/servers/status"
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }

        def status():
            resp = requests.get(url, headers=headers, timeout=_REQUEST_TIMEOUT)
            resp.raise_for_status()
            return resp.json()

        try:
            data = _call_with_deadline(status)
        except Exception:
            _logger.warning(
                "MCP health check failed",
                exc_info=True,
            )
            return

        # BooKAI lists the servers it is connected to; an entry that says
        # nothing about it is a connected one.
        connected_ids = {
            info.get("server_id")
            for info in data.get("servers", [])
            if info.get("connected", True)
        }
        connected = servers.filtered(lambda s: s.id in connected_ids)
        answers = {}
        for server in servers - connected:
            try:
                answers[server.id] = server._bookai_request(
                    "post",
                    f"/api/v1/mcp/servers/{server.id}/connect",
                    server._build_server_payload(),
                )
            except Exception:
                _logger.warning(
                    "MCP reconnect failed for %s",
                    server.name,
                    exc_info=True,
                )
                answers[server.id] = None

        # Only what changed is written: this runs every few minutes
        now_connected = connected.filtered(
            lambda s: s.connection_status != "connected" or s.status_message
        )
        if now_connected:
            now_connected.write(
                {"connection_status": "connected", "status_message": ""}
            )
        for server in servers - connected:
            answer = answers[server.id]
            if answer is None:
                vals = {"connection_status": "disconnected"}
            else:
                ok = answer.get("status", "error") == "ok"
                vals = {
                    "connection_status": "connected" if ok else "error",
                    "status_message": answer.get("message", ""),
                }
            if any((server[field] or "") != value for field, value in vals.items()):
                server.write(vals)

    # -----------------------------------------------------------------
    # Webhook payload
    # -----------------------------------------------------------------
    def _bookai_webhook_payload(self):
        return [{"server_id": rec.id, "name": rec.name} for rec in self]

    # -----------------------------------------------------------------
    # CRUD + webhooks
    # -----------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._notify_bookai_webhook("upsert")
        return records

    def write(self, vals):
        result = super().write(vals)
        skip = self._bookai_webhook_skip_fields
        if not skip.issuperset(vals.keys()):
            self._notify_bookai_webhook("upsert")
        return result

    def unlink(self):
        webhook_data = self._bookai_webhook_payload()
        # The tools of a server go with it, and with them their bindings to
        # agents. A tool left without its server would still be bound and
        # active, and BooKAI would look it up by name: with one entry of the
        # same server per agent, that is the entry (the key) of another agent.
        tools = (
            self.env["bookai.tool"]
            .sudo()
            .with_context(active_test=False)
            .search([("mcp_server_id", "in", self.ids)])
        )
        tools.with_context(active_test=False).agent_binding_ids.unlink()
        tools.unlink()
        result = super().unlink()
        self._notify_bookai_webhook_delete(webhook_data)
        return result
