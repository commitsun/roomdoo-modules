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


class McpServer(models.Model):
    _inherit = "mcp.server"

    def _get_instructions(self):
        """Add how to use the explorer to the servers that have its tools."""
        parent = getattr(super(), "_get_instructions", None)
        text = parent() if parent else ""
        names = self.sudo().tool_ids.mapped("function_name")
        if any((name or "").startswith(EXPLORER_PREFIX) for name in names):
            text = "\n\n".join(
                part for part in (text, EXPLORER_INSTRUCTIONS.strip()) if part
            )
        return text
