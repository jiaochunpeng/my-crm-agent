---
name: cx-data-load
description: Load CX data (emails, phone-calls-notes, member-notes, phone-call-transcripts) from Dynamics 365 CRM and store as monthly raw JSON under data/cx-data/raw/. Use when the CRM agent needs to refresh raw CX data for sentiment/pain-point analysis. Accepts a JSON array of {type, yearMonth} requests.
---

# Skill: cx-data-load

## Prerequisites

- Dynamics CRM MCP server must be connected
- `data/cx-data/raw/` directory should exist in the project root

## Type Mapping

| Type | MCP Tool | Filter Field |
|------|----------|-------------|
| `email` | `get_crm_emails(timestamp)` | `modifiedon` |
| `phone-calls-notes` | `get_crm_phonecalls(timestamp)` | `modifiedon` |
| `member-notes` | `get_crm_notes(timestamp)` | `modifiedon` |
| `phone-call-transcripts` | `get_crm_phonecalls_transcript(timestamp)` | `createdon` |

## Instructions

### Step 1: Receive Parameters

Accept a JSON array of load requests:

```json
[
  {"type": "email", "yearMonth": "2026-01"},
  {"type": "email", "yearMonth": "2026-02"},
  {"type": "phone-call-transcripts", "yearMonth": "2026-01"}
]
```

- `type` must be one of: `email`, `phone-calls-notes`, `member-notes`, `phone-call-transcripts`
- `yearMonth` format: `yyyy-mm` (e.g., `2026-01`, `2026-05`)

### Step 2: Load Data Per Request

For each request in the array:

**2a. Determine the date range.**
- `startDate`: first day of the month at midnight — `{yearMonth}-01T00:00:00Z`
- Pass this as the `timestamp` parameter to the MCP tool.

**2b. Call the MCP tool.**
Use the type mapping table above to pick the correct tool. Pass `startDate` as the `timestamp` argument.

**2c. Filter records client-side.**
Only keep records where the filter field (`modifiedon` or `createdon`) falls within the target month (`{yearMonth}-01` to `{yearMonth}-31`). This prevents bleed-over from later months.

**2d. Save raw JSON.**
Write the (possibly empty) array to:
```
data/cx-data/raw/{type}/{yearMonth}/data.json
```

- The directory `data/cx-data/raw/{type}/{yearMonth}/` must be created if it does not exist.
- If the MCP tool returns no records, write an empty JSON array `[]` to `data.json`.

### Step 3: Report Results

After processing all requests, report to the caller:

- Which type+yearMonth combinations were loaded
- How many records were stored for each
- Any errors (e.g., MCP tool failures)

Return the results as JSON for downstream processing:

```json
{
  "loaded": [
    {"type": "email", "yearMonth": "2026-01", "recordCount": 12},
    {"type": "phone-call-transcripts", "yearMonth": "2026-01", "recordCount": 0}
  ],
  "errors": []
}
```

## Notes

- Each load is scoped to specific type+month pairs.
- The raw directory structure is: `raw/{type}/{yearMonth}/data.json`
- Even when the MCP tool returns zero records, a blank JSON file (`[]`) is created so the curation step knows the month was attempted.
