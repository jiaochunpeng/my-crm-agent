---
name: pii-detector-crm
description: Identify PII fields in Dynamics CRM entities by analyzing attribute names and sample data, then write results to data/pii-fields.md for use by the CRM copy agent.
---

# PII Detection for Dynamics CRM

Automatically identify Personally Identifiable Information (PII) fields in CRM entities by analyzing attribute semantics and sample data values.

## 1. Objective

Detect PII columns in CRM entities (account, contact, lead, systemuser, etc.) and write the results to `data/pii-fields.md` for consumption by the CRM copy agent.

## 2. Detection Logic

Analyze fields based on two dimensions:

### Column Semantics
Check if attribute logical names contain sensitive keywords:
- `email`, `ssn`, `sin`, `tel`, `mobile`, `phone`, `fax`
- `address`, `street`, `city`, `postalcode`, `zip`
- `firstname`, `lastname`, `fullname`, `name`, `birthdate`, `birthday`
- `creditcard`, `cardnumber`, `bankaccount`, `routingnumber`
- `passport`, `driverlicense`, `nationalid`
- `password`, `secret`, `token`

### Pattern Matching
Validate sample data values against standard formats:
- **Email**: Contains `@` with `.` after it
- **Phone**: 8-15 digit string (possibly with `+`, `-`, spaces, `()`)
- **Name**: Mixed case alphabetic string, 2-50 chars
- **Address**: Contains numbers and street-type keywords

### Classification & Risk Levels

| Level | Category |
|-------|----------|
| **High** | Phone, SSN/ID, Bank account, Credit card, Passport |
| **Medium** | Email, Address, Birth date, Full name |
| **Low** | First name, Last name, City |

## 3. Tool Interaction Flow

1. **List entities**: Use `list_entities` or `get_custom_entities_metadata` to get all entities
2. **Get metadata**: For each relevant entity, use `get_entity_metadata` to retrieve Attributes with LogicalName and AttributeType
3. **Get sample data**: For entities with candidate PII fields, use `query_records` with `top=5` to fetch sample values
4. **Analyze**: Apply column semantics + pattern matching to detect PII
5. **Write output**: Save detected PII fields to `data/pii-fields.md`

## 4. Output Format

Write results to `data/pii-fields.md`:

```markdown
# PII Fields
- contact:emailaddress1
- contact:telephone1
- contact:mobilephone
- account:telephone1
- lead:emailaddress1
- systemuser:internalemailaddress
```

Each line is `- {entity_logical_name}:{attribute_logical_name}`.

## 5. Guidance

- Focus on standard entities known to carry PII: `account`, `contact`, `lead`, `systemuser`, `opportunity`
- Also scan custom entities with `IsCustomEntity == true`
- For each candidate attribute, query sample records to confirm the field actually contains PII-like data (not all string fields are PII)
- Include the field if there's reasonable confidence (>50% of sample values look like PII)
- Output only the markdown file — no conversational summary
