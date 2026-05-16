---
name: cx-data-load
description: Load notes, emails, and phonecalls incrementally from Dynamics CRM via MCP tools. Use when user requests data ingestion from CRM, or when analysis/curation needs fresh CRM data.
---

# CX Data Load

## Prerequisites

- Dynamics CRM MCP server must be connected
- `data/cx-data/raw/` directory should exist in the project root

## Instructions

### Step 1: Get Latest Load Timestamp

Read the latest load timestamp from `data/cx-data/raw/latest-load-time.json`:

```json
{
  "timestamp": {
    "latest-load-time": "1900-01-01T00:00:00Z"
  }
}
```

- If the file does not exist, create it with `latest-load-time` set to `1900-01-01T00:00:00Z`.
- The timestamp is used as the `modifiedon` filter for incremental loading.

### Step 2: Call MCP Tools

Call the following MCP tools, passing the timestamp from Step 1 as the `timestamp` argument:

1. `get_crm_notes(timestamp)` — returns notes as JSON
2. `get_crm_emails(timestamp)` — returns emails as JSON
3. `get_crm_phonecalls(timestamp)` — returns phone calls as JSON

### Step 3: Dump Raw Data

For each data type, write the JSON response to a file in `data/cx-data/raw/`:

- File naming pattern: `{type}-{yyyymmddHHMMSS}.json`
- Current timestamp format: 14 digits (e.g., `20260515154800`)
- Examples:
  - `notes-20260515154800.json`
  - `emails-20260515154800.json`
  - `phonecalls-20260515154800.json`

### Step 4: Update Load Timestamp

Overwrite `latest-load-time` in `data/cx-data/raw/latest-load-time.json` with the current timestamp (same value used in Step 3).

## Notes

- Always run load before curation to ensure data is fresh
- The raw directory will accumulate historical JSON files over time
