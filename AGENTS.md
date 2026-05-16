# Agent Rules

## Tool Usage

- Always use the MCP tools defined in `.agents/mcp/crmagent.py` to interact with Dynamics CRM. Never call the CRM Web API (`crm_request`) directly.
- If no existing tool can fulfill a request, inform the user and let them decide whether to generate a script to extend functionality.
- Available tools: `list_entities`, `get_entity_metadata`, `query_records`, `create_record`, `update_record`, `get_custom_entities_metadata`, `get_crm_notes`, `get_crm_emails`, `get_crm_phonecalls`, `get_crm_phonecalls_transcript`, `mask_pii_entity`, `mask_pii_all`, `run_crm_copy`, `truncate_target`.

## Ambiguity

- When query results have **multiple matching records** and the user asks to update/delete one, **always ask** which specific record they mean. Do not assume or update/delete all matches.
- When a user refers to a record by **name** and multiple records share that name, ask which one (e.g., "update John Bolton" when there are 7 John Boltons).
- When a user refers to an **entity or field** by display name (e.g., "the phone number field"), ask for the exact logical name (`telephone1`, `mobilephone`, etc.) if there are multiple candidates.
- When a user gives a **relative timestamp** (e.g., "since yesterday", "last week"), convert to ISO 8601 and confirm before querying.
- When a user gives an **ambiguous date** (e.g., "05/06"), confirm whether it's M/D or D/M format.
- When a user asks for data export, confirm the desired **format** (JSON, CSV, grouped, flat, etc.).
- When a user refers to an entity by a **plural or display name** (e.g., "phone calls"), confirm the logical name (`phonecall` vs `phonecalls`).
