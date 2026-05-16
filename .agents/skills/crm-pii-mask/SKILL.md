---
name: crm-pii-mask
description: Mask PII data in-place in a Dynamics 365 CRM using batch Web API updates. Use when the user wants to obfuscate or pseudonymize PII fields on existing CRM records. Preserves systemuser login emails. Works standalone and as a post-pii-detection step.
---

# CRM PII Masking Agent

Mask PII fields on existing Dynamics 365 CRM records in-place using the OData `$batch` API. The `systemuser` entity's `internalemailaddress` and `domainname` fields are always preserved.

## Prerequisites

1. The **pii-detector-crm** skill must be run first to generate `data/pii-fields.md`
2. CRM connection configured via `CRM_TENANT_ID`, `CRM_CLIENT_ID`, `CRM_CLIENT_SECRET`, `CRM_URL` env vars (falls back to hardcoded creds in `crmagent.py`)

## Workflow

### 1. Detect PII Fields (if not already done)

Invoke the `pii-detector-crm` skill to scan CRM entities and generate `data/pii-fields.md`.

### 2. Review PII Fields File

The file `data/pii-fields.md` contains lines like:
```markdown
# PII Fields
- contact:emailaddress1
- contact:telephone1
- account:telephone1
```

Edit this file to add/remove fields before masking. You can skip entities entirely by removing them.

### 3. Ask the User

1. Confirm the PII fields are correct.
2. Ask for masking mode: **star** (obfuscation) or **fake** (synthetic data).
3. Ask if they want a **dry run** first to preview changes.
4. Proceed with masking.

### 4. Apply Masking

Use `mask_pii_entity` for single entities or `mask_pii_all` for all entities in the PII file.

## Tools

| Tool | Purpose |
|---|---|
| `mask_pii_entity(entity_name, mode, dry_run, batch_size, pii_file)` | Mask PII for one entity |
| `mask_pii_all(mode, dry_run, batch_size, pii_file)` | Mask PII for all entities in file |

Parameters:
- `mode`: `"star"` (default, e.g., `j***@gmail.com`) or `"fake"` (synthetic)
- `dry_run`: `True` to preview changes without applying
- `batch_size`: Records per batch update (default 100)
- `pii_file`: Path to PII fields file (default `data/pii-fields.md`)

## Safety

- **systemuser login emails are never masked** — `internalemailaddress` and `domainname` are preserved
- Always recommend a **dry run first** before applying changes
- Always ask for **user confirmation** before modifying production data
