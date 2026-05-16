# CRM Copy Agent Skill

Copy data between two Dynamics 365 CRM environments with optional PII masking.

## Usage

The agent handles the full copy workflow:

1. Ask: "Enable PII masking? (yes/no)"
   - If yes, check for `data/pii-fields.md` or invoke the PII detection skill
2. Ensure both SOURCE_* and TARGET_* environment variables are set
3. Run: `python crm_copy_agent.py --mask-pii [--mask-mode star|fake]`

## Environment Variables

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

## Behavior

- Preserves source GUIDs on target for all copied records
- Resolves and remaps anchor entity GUIDs (organization, root BU) so FK references stay valid
- Truncates target via BulkDelete before copy (skips anchor entities)
- Copies in entity dependency order (parents before children)
- Recreates role-to-user N:N associations after copy
- On batch `CreateMultiple` failure, falls back to individual record inserts

- Fake mode uses `faker` to generate new values per call (non-deterministic)

## Known Limitations

- Full copy only (no incremental/delta sync)
- Sequential per-entity copy (no parallelism)
