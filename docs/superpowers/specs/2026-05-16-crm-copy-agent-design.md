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
  ├── Yes → Ask user: "Masking type? (1) Static (*) / (2) Fake values"
  │          │
  │          ├── Static → Load PII fields markdown → mask with * during copy
  │          └── Fake  → Load PII fields markdown → replace with synthetic values during copy
  │
  └── No  → Pure copy, no masking

Resolve anchor entities from target (org, root BU, app user)
  ↓ Build source→target GUID map

Resolve entity dependency order from CRM metadata (DAG via ManyToOneRelationships)

Truncate target (BulkDelete in reverse dependency order, skip anchors)
  ↓
Copy all entities (CreateMultiple in forward order, preserve source GUIDs, remap anchor FKs)
  ↓
Re-create N:N role-to-user associations
```

## Step-by-Step

### 1. PII Masking Prompt

When the copy job starts, the agent asks the user: *"Enable PII masking? (yes/no)"*. If yes, a second prompt asks: *"Masking type? (1) Static (*) obfuscation / (2) Fake synthetic values"*. The choice applies to the entire copy job.

- **Static obfuscation**: Replace parts of the value with `*` (e.g., `j***@gmail.com`, `041*******`)
- **Fake synthetic values**: Replace with realistic fake data (generated per value, not deterministic)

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

### 3. Anchor Entity Mapping (Pre-Copy)

Some entities cannot be truncated or are dangerous to modify on target. For these, we build a **source→target GUID map** before the copy starts. During copy, any FK field referencing these anchor entities gets remapped.

**Anchor entities (kept as-is on target):**

| Entity | Why skipped | Source GUID resolved via | Target GUID resolved via |
|---|---|---|---|
| `organization` | Can't delete/recreate | Query source | Query target |
| `businessunit` (root BU) | Can't delete/recreate | Query source, filter by `parentbusinessunitid == null` | Query target same filter |
| `systemuser` (app user) | Would break auth mid-copy | Query source by `domainname` or `azureactivedirectoryobjectid` | Query target same filter |

For root BU detection: the root BU has `parentbusinessunitid == null`. Child BUs are copyable normally.

**Resolution flow:**

1. For each anchor entity, query source → record GUID
2. Query target for the same logical record → record GUID
3. Build map: `{ source_guid: target_guid }`
4. When copying any entity, before writing each record, check if any FK field on that record has a value matching a source GUID in the anchor map. If so, substitute the target GUID.

The anchor map is also used for `organization` and `businessunit` even though we don't copy their records — we just need their target GUIDs for remapping.

### 4. Entity Dependency Resolution

Query `EntityDefinitions` with `$expand=ManyToOneRelationships` from the source CRM to build a dependency graph. Sort entities topologically:

- **Forward order** (parents before children) — used for copy
- **Reverse order** (children before parents) — used for truncation

Entities with no FK dependencies go first in forward order (they have no parents).

**Entity allowlist:** By default, only custom entities (`IsCustomEntity == true`) are included. A configurable allowlist at the top of the script specifies additional standard entities to include (e.g., `account`, `contact`, `lead`, `systemuser`, `role`, `team`, `businessunit`). A blocklist overrides the allowlist.

The following entities are always skipped (regardless of allowlist): `annotation`, `principalobjectaccess`, `queueitem`.

### 5. Truncate Target (BulkDelete)

For each entity in **reverse dependency order**:

1. Skip anchor entities (`organization`, root `businessunit`, app `systemuser`) from truncation
2. Submit a `BulkDelete` action with a `QuerySet` containing a `QueryExpression` with no criteria to match all records
3. Poll the async job status (`BulkDeleteOperation` entity) every 10 seconds until `statuscode` indicates completed or failed
4. On failure, log and continue (best-effort truncation per entity — next copy may produce duplicates if target had leftover data)

### 6. Copy Entities (CreateMultiple)

For each entity in **forward dependency order**:

1. Skip anchor entities (`organization`, root `businessunit`, app `systemuser`) from copy — they already exist on target
2. Query source for ALL records of that entity. Fetch all attributes (or a configurable set). Use pagination if needed (`$top=5000`, `$skip`).
3. For each record:
   - If masking is enabled and the entity:field matches a PII field, apply masking
   - Retain the source primary key GUID in the payload (e.g., `"contactid": "guid-from-source"`)
   - For each FK field on the record: check if its value exists as a key in the anchor GUID map. If yes, substitute the target GUID. The FK-to-entity mapping is available from `resolved_fks` in the entity metadata.
4. Chunk records into batches of up to 1000 and call `CreateMultiple` on the target:
   ```
   POST {TARGET_CRM_URL}/api/data/v9.2/{entitySetName}/Microsoft.Dynamics.CRM.CreateMultiple
   {
     "Targets": [ { "@odata.type": "Microsoft.Dynamics.CRM.{SchemaName}", ... }, ... ]
   }
   Where `SchemaName` is the entity schema name (e.g., `Account`, `Contact`, not the logical name `account`).
   ```
5. On batch failure, fall back to individual inserts for records in the failed batch (log which records failed)

### 7. Role Assignments (systemuserroles_association)

Roles are copied as regular entities. But the N:N relationship between `systemuser` and `role` is not part of record data — it's stored as an association. After all entities are copied:

1. Query source for each systemuser's `systemuserroles_association` to get assigned role IDs
2. For each role ID, remap through anchor map if needed
3. POST to target: `POST /systemusers({targetUserId})/systemuserroles_association/$ref` with `{"@odata.id": "/roles({targetRoleId})"}`

### 8. PII Masking Rules

Masking follows the [data-masking skill](/.agents/skills/data-masking/SKILL.md) pattern. Two strategies available, chosen at runtime:

**Option 1: Static Masking (Obfuscation)** — deterministic, same input always produces same output.

| Type | Strategy | Pattern | Example |
|---|---|---|---|
| Email | Pattern-based | First char + `***` + `@domain` | `j***@gmail.com` |
| Phone | Partial | First 3 digits + `********` | `041*******` |
| Name (first/last) | Partial | First char + `***` | `J***` |
| Address line | Partial | First 3 chars + `***` | `123***` |

**Option 2: Fake Values (Pseudonymization)** — replaces each value with realistic synthetic data using the `faker` library. Mapping is per-field-type:

| Type | Faker method | Example output |
|---|---|---|
| Email | `faker.email()` | `john.doe@example.com` |
| Phone | `faker.phone_number()` | `(555) 123-4567` |
| Name | `faker.first_name()` / `faker.last_name()` | `James` |
| Address | `faker.address()` | `123 Main St, Springfield` |

Fake values are generated fresh for each record (not deterministic). This is useful for test environments where realistic data is preferred over obvious obfuscation.

A summary log of masked fields (entity:field and count) is printed during copy for both modes.

## Components

### `CrmConnection`
Wraps authentication and HTTP requests for a single CRM environment. Methods: `get_entity_metadata()`, `query_records()`, `bulk_delete()`, `create_multiple()`, `query_anchor_guid()`.

### `AnchorMapper`
Queries both source and target for anchor entity records (organization, root BU, app systemuser). Builds and exposes a source→target GUID lookup table. Provides a `remap(record, entity_metadata)` method that applies substitutions to FK fields referencing anchor entities.

### `EntityDependencyResolver`
Takes entity metadata, builds a directed graph from FK relationships, returns forward and reverse topological order.

### `PiiMasker`
Loads PII fields from markdown file. Masks values based on field name heuristics (email vs phone vs name vs address). Supports two modes: `MaskMode.STAR` (deterministic `*` masking) and `MaskMode.FAKE` (non-deterministic synthetic values via `faker`).

### `CopyOrchestrator`
Coordinates the full flow: prompt → detect PII → resolve anchors → resolve order → truncate → copy → reassign roles. Reports progress per entity.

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
