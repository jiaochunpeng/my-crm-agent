---
name: pii-detector-crm
description: Identify PII fields in Dynamics CRM entities by calling the central `pii` MCP server's `classify_column` tool against column metadata and sample data, then write results to data/pii-fields.md for use by the CRM copy agent.
---

# PII Detection for Dynamics CRM

Identify PII fields in CRM entities using deterministic classification via the central `pii` MCP server. The earlier LLM-keyword heuristic is gone — classification now lives in `pii.classifier.classify_column` (column-name regex + Presidio confirmation on samples).

## 1. Objective

For each relevant entity, classify every attribute as PII or not by calling `pii.classify_column(name, samples)`. Write confirmed PII fields to `data/pii-fields.md`.

## 2. Workflow

1. **Pick entities to scan.** Standard PII-bearing: `account`, `contact`, `lead`, `systemuser`, `opportunity`. Also scan custom entities: call `get_custom_entities_metadata()`.
2. **For each entity:**
   - Call `get_entity_metadata(entity_name)` to get the attribute list.
   - Call `query_records(entity_name, select="*", top=5)` to fetch sample data.
   - For each attribute with `AttributeType` in `{String, Memo, EmailAddress, Phone}`:
     - Build `samples = [str(record[attr_logical_name]) for record in samples if record.get(attr_logical_name)]`
     - Call `pii.classify_column(name=attr_logical_name, samples=samples)`.
     - If `verdict.is_pii`: append `- {entity_name}:{attribute_logical_name}` to results.
3. **Write** results to `data/pii-fields.md` (sorted, deduplicated).

## 3. Output format

`data/pii-fields.md`:
```markdown
# PII Fields
- contact:emailaddress1
- contact:telephone1
- contact:mobilephone
- account:telephone1
- lead:emailaddress1
- systemuser:internalemailaddress
```

Each line: `- {entity_logical_name}:{attribute_logical_name}`.

Mask mode is **not** encoded here — it's resolved at mask-time from `pii.modes.DEFAULT_MODE_BY_ENTITY` or per-call overrides.

## 4. Guidance

- Skip metadata-only attributes (`*id`, `*code`, `createdon`, `modifiedon`, etc.) — `classify_column` will return `is_pii: False` for them, but you can skip them upfront to save calls.
- For `systemuser`, classify normally but be aware that masking will preserve `internalemailaddress` and related login fields (enforced by crmagent itself, not by detection output).
- If sample data is missing for an attribute (entity has zero records, or the attribute is always null), call `classify_column` with `samples=[]` — it will return `is_pii: False` with a reason of "no samples to confirm". Do NOT flag the column as PII without confirmation.
- Output only the markdown file — no conversational summary.
