# CRM Copy Agent — Design Spec

## Overview

An agent that copies data between two Dynamics 365 CRM environments with optional PII masking. Reads all entities from a source CRM, optionally masks PII fields, truncates the target CRM, then writes all records preserving source GUIDs.

## Architecture

A single standalone Python script (`crm-copy-agent.py`) that functions as both an MCP tool and a CLI entry point. It manages two CRM connections:

- **Source CRM** — read-only, query all records
- **Target CRM** — truncate then write

Configuration via environment variables:

| Variable | Description |
|---|---|
| `SOURCE_TENANT_ID` | Source Azure AD tenant |
| `SOURCE_CLIENT_ID` | Source app registration |
| `SOURCE_CLIENT_SECRET` | Source client secret |
| `SOURCE_CRM_URL` | Source Dynamics 365 org URL |
| `TARGET_TENANT_ID` | Target Azure AD tenant |
| `TARGET_CLIENT_ID` | Target app registration |
| `TARGET_CLIENT_SECRET` | Target client secret |
| `TARGET_CRM_URL` | Target Dynamics 365 org URL |

## Flow

```
Ask user: "Enable PII masking?"
  ├── Yes → Load PII fields markdown (or invoke external skill to generate it)
  │          → Apply masking during copy
  └── No  → Pure copy, no masking

Resolve entity dependency order from CRM metadata (DAG via ManyToOneRelationships)

Truncate target (BulkDelete in reverse dependency order)
  ↓
Copy all entities (CreateMultiple in dependency order, preserve source GUIDs)
```

## Step-by-Step

### 1. PII Masking Prompt

When the copy job starts, the agent asks the user: *"Enable PII masking? (yes/no)"*. The answer applies to the entire copy job.

### 2. PII Detection

If masking is enabled:

1. Check for `data/pii-fields.md` (or path specified by env var `PII_FIELDS_FILE`)
2. If the file exists, parse it — expected format:
   ```markdown
   # PII Fields
   - contact:emailaddress1
   - contact:telephone1
   - account:telephone1
   - lead:emailaddress1
   ```
3. If the file does NOT exist, invoke the external skill to generate it (e.g., by calling an MCP tool or running a script that analyzes entity metadata and writes the file)

### 3. Entity Dependency Resolution

Query `EntityDefinitions` with `$expand=ManyToOneRelationships` from the source CRM to build a dependency graph. Sort entities topologically:

- **Forward order** (parents before children) — used for copy
- **Reverse order** (children before parents) — used for truncation

Entities with no FK dependencies go first in forward order (they have no parents).

Exclude system entities that should not be copied by default:
- `annotation`, `principalobjectaccess`, `systemuser`, `businessunit`, `organization`, `queue`, `queueitem`
- Any entity where `IsCustomEntity == false` unless explicitly included via a configurable allowlist
The allowlist and blocklist are defined in a config dict at the top of the script.

### 4. Truncate Target (BulkDelete)

For each entity in **reverse dependency order**:

1. Submit a `BulkDelete` action with a `QuerySet` containing a `QueryExpression` with no criteria to match all records
2. Poll the async job status (`BulkDeleteOperation` entity) every 10 seconds until `statuscode` indicates completed or failed
3. On failure, log and continue (best-effort truncation per entity — next copy may produce duplicates if target had leftover data)

### 5. Copy Entities (CreateMultiple)

For each entity in **forward dependency order**:

1. Query source for ALL records of that entity. Fetch all attributes (or a configurable set). Use pagination if needed (`$top=5000`, `$skip`).
2. For each record:
   - If masking is enabled and the entity:field matches a PII field, apply masking
   - Retain the source primary key GUID in the payload (e.g., `"contactid": "guid-from-source"`)
   - Retain all FK fields — GUIDs are preserved across environments so references stay valid
3. Chunk records into batches of up to 1000 and call `CreateMultiple` on the target:
   ```
   POST {TARGET_CRM_URL}/api/data/v9.2/{entitySetName}/Microsoft.Dynamics.CRM.CreateMultiple
   {
     "Targets": [ { "@odata.type": "Microsoft.Dynamics.CRM.{SchemaName}", ... }, ... ]
   }
   Where `SchemaName` is the entity schema name (e.g., `Account`, `Contact`, not the logical name `account`).
   ```
4. On batch failure, fall back to individual inserts for records in the failed batch (log which records failed)

### 6. PII Masking Rules

| Type | Pattern | Example |
|---|---|---|
| Email | First char + `***` + `@domain` | `j***@gmail.com` |
| Phone | First 2 digits + `********` | `04********` |
| Name (first/last) | First char + `***` | `J***` |
| Address line | First 3 chars + `***` | `123***` |

The `@domain` part of email is preserved to maintain data utility. All masking is deterministic (same input → same masked output) to avoid inconsistency within the copy.

## Components

### `CrmConnection`
Wraps authentication and HTTP requests for a single CRM environment. Methods: `get_entity_metadata()`, `query_records()`, `bulk_delete()`, `create_multiple()`.

### `EntityDependencyResolver`
Takes entity metadata, builds a directed graph from FK relationships, returns forward and reverse topological order.

### `PiiMasker`
Loads PII fields from markdown file. Masks values based on field name heuristics (email vs phone vs name vs address). Idempotent.

### `CopyOrchestrator`
Coordinates the full flow: prompt → detect PII → resolve order → truncate → copy. Reports progress per entity.

## Error Handling

- Non-fatal per entity: if one entity copy fails, log and continue to the next
- Fatal on auth failures (stop immediately)
- Batch failures fall back to individual inserts per record
- Truncation failures: log and continue (best effort — copy may produce duplicates if target already has data)

## Testing

- Unit tests for `PiiMasker` (masking rules, edge cases)
- Unit tests for `EntityDependencyResolver` (DAG construction, cycle detection, topological sort)
- Integration test: copy a small entity (e.g., `account`) between two test environments with and without masking
- Test truncation `BulkDelete` polling and completion detection

## Out of Scope (v1)

- Incremental/delta sync (full copy only)
- Data validation after copy (counts comparison)
- Alternate key-based upsert
- Parallel entity copy (sequential per entity to simplify FK preservation)
