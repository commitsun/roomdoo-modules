The agents core of BookAI without the PMS: LLM accounts, agents (with their
tools, knowledge base documents and delegations), tools, MCP servers,
execution traces and steps, audit log, usage, WhatsApp accounts and phones.

It is a port of `pms_bookai` (16.0) that keeps the same model and field names,
so the BookAI backend and its SDK read it without changes. The fields that
pointed to `pms.property` point to the new generic model `bookai.site` and keep
their names: `property_scope_ids` on agents, `pms_property_ids` on knowledge
base documents and `pms_property_id` on executions, audit log and usage.

Changes to agents, tools, documents, LLM accounts, MCP servers, WhatsApp
accounts and sites are sent to the backend as fire-and-forget webhooks; a site
goes as a hotel (`property_updated`, with its WhatsApp number), so the backend
has a property for it.
