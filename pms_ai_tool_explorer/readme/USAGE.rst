Ask Claude, or another MCP client, as usual. The instructions of the server
tell it to look for the meaning in the glossary, the place of the data with
``explorer_schema``, the computation with ``explorer_code`` and then to query
with ``explorer_sql``, passing the question of the person as ``purpose``.

The administrators review the patterns with ``explorer_usage`` or in
*AI > Explorer > Calls*, grouped by pattern, and turn the frequent ones into
specific tools.

To change data, ask for it in words. The client finds the records, previews
the change with ``explorer_write`` and shows the differences and the
warnings; only after an explicit OK does it confirm. Ask it to undo a change
with its log number: ``explorer_undo`` shows what it would put back and also
waits for an OK. *AI > Explorer > Calls*, filtered by *Changes*, lists the
previews, the applied changes and the undone ones, with the values before
and after.
