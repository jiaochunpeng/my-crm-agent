# Skill: cx-data-curate

## Prerequisites

- `cx-data-load` skill must have been run first so raw data exists
- Raw JSON files present in `data/cx-data/raw/{type}/{yearMonth}/data.json`

## Instructions

### Step 1: Receive Parameters

Accept a JSON array of curation requests:

```json
[
  {"type": "email", "yearMonth": "2026-01"},
  {"type": "phone-call-transcripts", "yearMonth": "2026-02"}
]
```

- `type` must be one of: `email`, `phone-calls-notes`, `member-notes`, `phone-call-transcripts`
- `yearMonth` format: `yyyy-mm`

### Step 2: Curate Per Request

For each request:

**2a. Read raw data.**
Read `data/cx-data/raw/{type}/{yearMonth}/data.json`. If the file does not exist, skip and report an error.

**2b. Handle empty data.**
If the JSON array is empty `[]`, create a blank curated markdown file:

```markdown
# {type} — {yearMonth}

No data available for this period.

_Curated at: {current-iso-timestamp}_
```

Write this to `data/cx-data/curated/{type}/{yearMonth}.md`.

**2c. Remove noise.**
For each record in the raw data, clean text fields:
- **Greetings/Sign-offs**: "Hi", "Hello", "Hope you're doing well", etc.
- **Phone call auto instructions**: "This call may be recorded", "Press 1 for...", automated menus
- **Irrelevant content**: Any non-business discussion
- **Keep**: business issues, customer concerns, resolutions, action items, decisions, technical details

**2d. Generate curated markdown.**
Create a curated markdown file at `data/cx-data/curated/{type}/{yearMonth}.md`:

```markdown
# {type} — {yearMonth}

**Source**: data/cx-data/raw/{type}/{yearMonth}/data.json
**Records in source**: {count}
**Curated at**: {current-iso-timestamp}

---

### Record {n}: {record_id} | {timestamp}

**Sentiment**: Positive/Negative/Neutral/Mixed

**Summary**:
{1-3 sentence narrative}

**Key Issues**:
- {issue 1}
- {issue 2}

**Entities Mentioned**: {comma-separated}

**Action Items**:
- {follow-up or commitment}

**Tags**: `#tag1` `#tag2`

---
```
Repeat the `---` section block for each record.

The format adapts per type:
- **email** — Use subject line, sender, description text
- **phone-calls-notes** — Use description, subject, direction
- **member-notes** — Use notetext, subject
- **phone-call-transcripts** — Use speaker transcripts (already grouped from MCP tool)

### Step 3: Report Results

Return results as JSON:

```json
{
  "curated": [
    {"type": "email", "yearMonth": "2026-01", "recordCount": 12, "file": "data/cx-data/curated/email/2026-01.md"},
    {"type": "phone-call-transcripts", "yearMonth": "2026-01", "recordCount": 0, "file": "data/cx-data/curated/phone-call-transcripts/2026-01.md"}
  ],
  "errors": []
}
```

## Notes

- There is **no** `latest-curate-time.json`. Each curation is scoped to specific type+month pairs.
- The curated directory structure is: `curated/{type}/{yearMonth}.md`
- Each month+type is a single markdown file (not wiki pages)
- Even when raw data is empty, a blank markdown file is created so downstream queries know the period was checked
