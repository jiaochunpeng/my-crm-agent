---
name: dynamics-crm-query
description: Query and manage Dynamics CRM data via MCP. Use when user needs to explore CRM entities, get metadata, add/modify records, or export query results to CSV.
---

# Dynamics CRM Query

## Prerequisites

Ensure the MCP server is connected to your Dynamics CRM instance. The available MCP tools depend on your CRM connection configuration.

## Instructions

### Step 1: Summarize Available MCP Tools

When user asks what tools are available or wants an overview of CRM capabilities:
1. Use `tools_list` to list all available MCP tools
2. Summarize the tools into categories: Connection, Metadata, CRUD Operations, Query/Export

### Step 2: Query Entity Metadata

When user wants to know about entity structure, columns, or properties:
1. Ask user for the entity name (e.g., "account", "contact", "opportunity")
2. Use `get-metadata` tool with the entity name to retrieve:
   - Primary key field
   - All attribute columns and their types
   - Display names and descriptions
3. Present the metadata in a clear table format

### Step 3: Add New Record

When user wants to create a new CRM record:
1. Confirm which entity to create (e.g., account, contact)
2. Ask for the required fields and their values
3. Use the appropriate MCP create tool (e.g., `create-account`, `create-contact`)
4. Confirm the record was created and provide the new record ID

### Step 4: Modify Record Field Values

When user wants to update an existing record:
1. Confirm the entity type and record ID
2. Ask which fields to update and their new values
3. Use the appropriate MCP update tool (e.g., `update-record`)
4. Confirm the update was successful

### Step 5: Query and Export to CSV

When user wants to run a query and export results:
1. Understand what data user wants (entity type, filters, fields)
2. Use the appropriate query tool (e.g., `query-entities` or similar)
3. Format the results as a table
4. Offer to export to CSV if results are substantial or user requests it

## Common Entities

- account - Company/business accounts
- contact - Individual contacts
- opportunity - Sales opportunities
- lead - Sales leads
- incident - Cases/support tickets

## Notes

- Always confirm entity names and IDs before making changes
- Use metadata queries to understand field requirements before create/update operations
- Warn user about required fields when creating records