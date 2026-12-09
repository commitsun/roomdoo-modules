from odoo import models

EXPLORER_PREFIX = "_ai_explorer_"
EXPLORER_INSTRUCTIONS = """\
The explorer tools read the production Odoo of the hotels (Odoo 16 with the
PMS): real data. Answer in the language of the person.

How to work:
1. Meaning: for business words (occupancy, ADR, production, folio...), look
   them up first with pms_glossary_search, when it is available.
2. Where the data is: explorer_schema (search a word, then table or model).
   Never guess the name of a table or a column.
3. How something is computed: explorer_code (search the code, read a file,
   or method to see every definition of a method in this installation).
4. The data: explorer_sql runs one SELECT. Start small (one hotel, one
   month, LIMIT), aggregate in SQL, and use export=csv for long lists.
5. Always pass purpose with the question of the person, word for word.

Rules of the data:
- Datetime columns are in UTC without time zone; date columns are local.
- Translatable fields are jsonb by language: name->>'es_ES'.
- A folio groups one or more reservations; a reservation is one room, and
  its lines (pms_reservation_line) are its nights.
- Cancelled reservations have state 'cancel': leave them out unless asked.
- Check in the glossary whether an amount includes taxes before adding up.
- Some columns are hidden (secrets, identity documents, bank accounts):
  name the columns you need instead of using *.
- explorer_sql sees every hotel and company, without the record rules of
  Odoo: the data stays within the team.
- When a query is too slow or too heavy, narrow the dates or the hotels.
"""
EXPLORER_WRITE_INSTRUCTIONS = """\
Changes (explorer_write and explorer_undo):
- They change real data as the person: with their permissions, and the
  chatter shows them as the author. Nothing is ever deleted: archive instead.
- Find the model, its fields and its action methods with explorer_schema
  (model) and, if needed, what a method does with explorer_code (method).
  Find the ids with explorer_sql first and pass record_ids.
- First call with confirm=false: the change is made in a simulation that is
  undone. It returns the differences field by field, the records it would
  create and what would leave Odoo: notification rules, automations, emails,
  jobs, channel exports, door codes, connections.
- Explain that preview to the person in plain words, warnings included. Only
  after their explicit OK, call again with exactly the same arguments,
  confirm=true and the confirmation_token. Never confirm on your own, and ask
  again if anything is unclear.
- mode=normal (default) runs everything as the screen of Odoo does,
  notifications included. mode=silent is for fixing data: no notification
  rule or automation runs, and the change is refused if anything would leave
  Odoo.
- At most 50 records per change: split bigger changes and confirm each one.
- A confirmed change returns a log_id: explorer_undo with it puts back the
  previous values, or archives what was created, if nobody changed them
  since. Calls to methods and wizards cannot be undone: say so before.
- Channex: a pricelist is sold there by creating its
  channel.channex.product.pricelist (odoo_id, backend_id); the agency of a
  channel is agency_id of channel.channex.channel. Two actions talk to
  Channex at once and are not simulated: connecting a property (wizard
  channel.connect.wizard with res_model pms.property, res_id, backend_id of
  the Channex backend and mode new or manual, method action_connect) and
  synchronising everything (call action_channex_sync_all on
  channel.channex.backend). Their preview only describes them, and they
  cannot be undone: say so before confirming.
"""


class McpServer(models.Model):
    _inherit = "mcp.server"

    def _get_instructions(self):
        """Add how to use the explorer to the servers that have its tools."""
        parent = getattr(super(), "_get_instructions", None)
        text = parent() if parent else ""
        names = self.sudo().tool_ids.mapped("function_name")
        if any((name or "").startswith(EXPLORER_PREFIX) for name in names):
            parts = [text, EXPLORER_INSTRUCTIONS.strip()]
            if f"{EXPLORER_PREFIX}write" in names:
                parts.append(EXPLORER_WRITE_INSTRUCTIONS.strip())
            text = "\n\n".join(part for part in parts if part)
        return text
