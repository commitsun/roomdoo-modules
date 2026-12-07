Generic AI tools for a trusted team, served over MCP with the guardrails of
``pms_ai_tool``. They let the team ask anything to the database and log every
question, so that what is asked again and again becomes a specific tool
before it reaches the rest of the company.

* ``explorer_sql``: one free ``SELECT`` on the whole database, read only. It
  runs as a PostgreSQL user of its own, never as the user of Odoo: that user
  can only read, column by column, the tables of the installed models, minus
  secrets, identity documents and bank accounts. It does not apply the record
  rules of Odoo. Each query is checked to be one read statement, its plan cost
  is estimated before running it, rows are limited (500, or a CSV file of up
  to 100,000 rows that only the user can download), and each person runs one
  query at a time.
* ``explorer_schema``: where the data is. Tables and columns by a word, the
  columns of a table with their meaning and which ones can be read, an Odoo
  model with its fields, the modules that define it and its action methods,
  and the installed modules.
* ``explorer_code``: the code that runs in the installation, read from the
  installed modules: search, read a file, or see every definition of a method
  in the order they run. Obvious secrets are hidden.
* ``explorer_usage``: for the administrators, the calls of a period grouped
  into patterns, with the questions of the people.

Every call is logged with the question of the person (``purpose``), the
query or the arguments, a fingerprint that groups the calls that only differ
in their values, the tables touched, the rows, the duration and the error, in
a transaction of its own. The data returned is never logged.

Servers with these tools also send the AI client instructions on how to use
them, when ``ai_oca_mcp`` supports the instructions of a server.
