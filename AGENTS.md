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

## Sentiment & Pain-Point Query Workflow

When the user asks about **sentiment, pain points, common issues, or complaints** in CRM data:

### Step 1: Ask for Scope

Ask the user to choose:
1. **Time range**: "this year", "last X months", "last year", or custom
2. **Type(s)**: `email`, `phone-calls-notes`, `member-notes`, `phone-call-transcripts`, or `all`

### Step 2: Convert to Month Range

Convert the time range to `yyyy-mm` strings based on the current date (2026-05-21):
- "this year" → `2026-01` through `2026-05`
- "last X months" → current month minus X through current month
- "last year" → `2025-01` through `2025-12`
- custom → parse accordingly

### Step 3: Check Curated Files

For each combination of type × month, check if:
```
data/cx-data/curated/{type}/{yyyy-mm}.md
```

**If ALL months for ALL requested types exist** → read them and answer the user's question directly.

**If some are missing** → report which type+month pairs are missing and ask:
> "The following data is missing: [list]. Would you like to refresh (load from CRM)?"

### Step 4: Handle User Response

- **If user says no** → use whatever curated files exist to answer.
- **If user says yes** → proceed to Step 5.

### Step 5: Trigger Load → Curate Pipeline

Build a JSON array of missing `{type, yearMonth}` pairs and pass it to `cx-data-load`:

```
cx-data-load receives: [{"type": "email", "yearMonth": "2026-01"}, {"type": "phone-call-transcripts", "yearMonth": "2026-01"}]
```

After `cx-data-load` completes and returns results, pass the same array to `cx-data-curate`:

```
cx-data-curate receives: [{"type": "email", "yearMonth": "2026-01"}, {"type": "phone-call-transcripts", "yearMonth": "2026-01"}]
```

After curation completes, read the newly created curated files and answer the user's question.

### Data Storage Rules

- **Raw**: `data/cx-data/raw/{type}/{yyyy-mm}/data.json` — per-type per-month JSON files
- **Curated**: `data/cx-data/curated/{type}/{yyyy-mm}.md` — per-type per-month markdown files
- **Empty data**: Even when MCP tools return no data, create blank JSON (`[]`) in raw and blank markdown in curated
- **No timestamp tracking files**: `latest-load-time.json` and `latest-curate-time.json` are no longer used
- **Type names**: `email`, `phone-calls-notes`, `member-notes`, `phone-call-transcripts` (hyphenated, lowercase)
