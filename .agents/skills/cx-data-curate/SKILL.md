---
name: cx-data-curate
description: Curate raw CRM notes, emails, and phonecalls data into historical markdown files using LLM wiki methodologies. Use when asked about customer sentiment, key issues, or after cx-data-load completes.
---

# CX Data Curate

Uses the **LLM wiki methodology** with three layers:

- **Raw sources** — `data/cx-data/raw/` — immutable JSON files from the CRM. Never modified.
- **The wiki** — `data/cx-data/curated/` — LLM-generated and maintained markdown files. The LLM owns this layer entirely.
- **The schema** — This SKILL.md plus `AGENTS.md` entries. Tells the LLM how the wiki is structured, what conventions to follow, and what workflows to execute.

Three operations: **Ingest** (core curation), **Query** (answer from the wiki), **Lint** (health-check the wiki).

## Prerequisites

- `cx-data-load` skill must have been run first so raw data exists
- Data files present in `data/cx-data/raw/`

## Wiki Structure

All files live under `data/cx-data/curated/`:

```
curated/
├── notes.md              # Narrative entries for notes/annotations
├── emails.md             # Narrative entries for emails
├── phonecalls.md         # Narrative entries for phone calls
├── entities.md           # Entity pages (people, accounts, products)
├── issues.md             # Issue tracking (recurring problems, status)
├── sentiment.md          # Daily sentiment aggregates (rolling timeline)
├── relationships.md      # Entity-to-entity relationships
├── index.md              # Content catalog — every wiki page listed with link and summary
└── log.md                # Append-only chronological record of every operation
```

## Operations

### Operation: Ingest

Process new raw data and integrate it into the wiki. Run when fresh CRM data arrives.

#### Step 1: Get Latest Curate Timestamp

Read the latest curate timestamp from `data/cx-data/curated/latest-curate-time.json`:

```json
{
  "timestamp": {
    "latest-curate-time": "1900-01-01T00:00:00Z"
  }
}
```

- If the file does not exist, create it with `latest-curate-time` set to `1900-01-01T00:00:00Z`.

#### Step 2: Read Uncurated Raw Files

List all JSON files in `data/cx-data/raw/` and identify which ones have not yet been curated.

- Parse the timestamp from each filename (the `yyyymmddHHMMSS` portion after the type prefix and hyphen, before `.json`)
- Only process files where the filename timestamp is **later than** the `latest-curate-time` from Step 1
- Group files by type: `notes-*`, `emails-*`, `phonecalls-*`

#### Step 3: Remove Noise

For each raw JSON file, read the records and remove noise from text fields:

- **Greetings**: "Hi", "Hello", "Hope you're doing well", sign-offs, etc.
- **Phone call auto instructions**: "This call may be recorded", "Press 1 for...", automated menus
- **Irrelevant content**: Any text not related to business discussions
- Keep: business issues, customer concerns, resolutions, action items, decisions, technical details

#### Step 4: Write Wiki Pages

For each cleaned record, update the following wiki pages:

**4a. Narrative entry.** Append a new section to `notes.md`, `emails.md`, or `phonecalls.md`:

```markdown
### [{record_id}] {timestamp} | {type}

**Sentiment:** Positive/Negative/Neutral/Mixed — {brief reasoning}

**Summary:**
{1-3 sentence narrative}

**Key Issues:**
- {issue 1}
- {issue 2}

**Entities Mentioned:** {person, account, product names}

**Action Items:**
- {follow-up or commitment}

**Tags:** `#tag1` `#tag2`
```

**4b. Entity pages.** Update `entities.md`. For each entity mentioned, use a YAML block. If the entity already exists, append the new interaction to its block and refresh `last_seen`. If new, add a block:

```yaml
- name: "Acme Corp"
  type: account
  first_seen: 2024-01-15T10:30:00Z
  last_seen: 2024-06-20T14:15:00Z
  interactions:
    - date: 2024-06-20T14:15:00Z
      type: email
      summary: "Discussed contract renewal"
      record_id: "annotation-id-123"
  aliases: []
  related_entities: ["Jane Smith"]
```

**4c. Issues page.** Update `issues.md`. If the issue is new, add a block. If it already exists, increment `occurrence_count`, update `last_occurrence`, and append the new record:

```yaml
- issue: "Billing discrepancy"
  first_occurrence: 2024-01-10T09:00:00Z
  last_occurrence: 2024-06-18T16:30:00Z
  occurrence_count: 7
  status: ongoing
  records:
    - date: 2024-06-18T16:30:00Z
      record_id: "annotation-id-456"
      snippet: "Customer disputed charge of $499"
  tags: ["#billing"]
```

**4d. Sentiment page.** Update `sentiment.md`. Daily aggregates. If the date already has an entry, add to its counts. Otherwise append a new entry:

```yaml
- date: 2024-06-20
  positive: 1
  negative: 2
  neutral: 4
  mixed: 0
```

**4e. Relationships page.** Update `relationships.md`. Add a block for each entity pair relationship observed. If the pair already exists, update `last_observed` and append the new record_id:

```yaml
- entity_a: "Jane Smith"
  entity_b: "Acme Corp"
  relationship: "employee_of"
  first_observed: 2024-01-15T10:30:00Z
  last_observed: 2024-06-20T14:15:00Z
  evidence_records: ["annotation-id-123", "annotation-id-456"]
```

**4f. Index.** Update `index.md`. Ensure every wiki page is listed with a link and one-line summary. If new entries were added to any page, the index does not need per-entry detail — just ensure the page is listed:

```markdown
## Wiki Index

### Narrative Pages
- [notes.md](notes.md) — {count} note entries, last updated {timestamp}
- [emails.md](emails.md) — {count} email entries, last updated {timestamp}
- [phonecalls.md](phonecalls.md) — {count} phone call entries, last updated {timestamp}

### Structured Pages
- [entities.md](entities.md) — {count} entities tracked
- [issues.md](issues.md) — {count} issues tracked
- [sentiment.md](sentiment.md) — daily sentiment from {earliest} to {latest}
- [relationships.md](relationships.md) — {count} relationships tracked
```

#### Step 5: Log the Operation

Append an entry to `log.md`:

```markdown
## [2024-06-20T14:30:00Z] ingest
- **Files processed:** notes-20240620140000.json
- **Records curated:** 3 notes
- **Pages updated:** notes.md, entities.md, issues.md, sentiment.md, relationships.md, index.md
```

#### Step 6: Update Curate Timestamp

Overwrite `latest-curate-time` in `data/cx-data/curated/latest-curate-time.json` with the current timestamp.

### Operation: Query

Answer questions using the wiki, not raw source files.

1. Read `index.md` to find relevant pages.
2. Read the identified pages.
3. Synthesize an answer with citations to record_ids.
4. If the answer is substantial (trend analysis, comparison, new insight), file it back into the wiki as a new page under `curated/reports/` and update `index.md` and `log.md`.

### Operation: Lint

Periodically health-check the wiki:

- **Stale data**: Are there raw source files with timestamps newer than `latest-curate-time` that were never ingested?
- **Orphan entities**: Entities in `entities.md` with zero interactions?
- **Stale issues**: Issues with `status: ongoing` but no new records in 30+ days — flag for review.
- **Index drift**: Does `index.md` accurately list all pages and their rough state?
- **Missing cross-references**: Entities mentioned in narrative entries but missing from `entities.md`?

Report findings to the user and suggest follow-ups.

## Triggering

cx-data-load and cx-data-curate should be executed sequentially when the user:

- Asks about customer sentiment trends
- Asks about common issues or pain points
- Wants analysis of recent CRM interactions
- Requests business intelligence from CRM data

## Notes

- Narrative files (`notes.md`, `emails.md`, `phonecalls.md`) are **append-only** — previous entries are never modified
- Structured pages (`entities.md`, `issues.md`, `sentiment.md`, `relationships.md`) are **upserted** — update existing entries rather than duplicating
- The `log.md` is append-only. Each entry starts with `## [{iso timestamp}] {operation}` so you can parse it with `grep "^## \[" log.md | tail -5`
- `index.md` is rewritten on every ingest to stay current
- Original record_ids provide traceability back to raw JSON files
- Run cx-data-load first, then cx-data-curate
- The schema (this SKILL.md + AGENTS.md) co-evolves as the team figures out what works
