In *Settings > BooKAI*, set the base URL of the BookAI backend and the bearer
token of this database (system parameters `pms_bookai.api_endpoint` and
`pms_bookai.api_token`), and the Odoo user and API key the backend uses to read
the agents. Create at least one *Site* in *BookAI > Configuration > Sites*.

LLM accounts can carry the price per million input and output tokens, in
euros, that the backend uses when LiteLLM does not know the model.
