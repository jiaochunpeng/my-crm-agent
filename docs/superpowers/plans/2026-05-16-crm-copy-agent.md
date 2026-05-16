# CRM Copy Agent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a Python script that copies all entities between two Dynamics 365 CRM environments with optional PII masking, preserving source GUIDs and remapping anchor entities (org, root BU, app user).

**Architecture:** A single-file Python script (`crm-copy-agent.py`) acting as a CLI tool with env-var-based dual CRM connection config. Components: CrmConnection (HTTP+auth), EntityDependencyResolver (DAG topological sort), AnchorMapper (source→target GUID remap for non-copyable entities), PiiMasker (field-level value masking), CopyOrchestrator (full flow coordination).

**Tech Stack:** Python 3, `requests`, `msal`, `FastMCP` (follows existing project patterns).

---

## File Structure

| File | Purpose |
|---|---|
| `crm-copy-agent.py` | Standalone CLI + MCP tool. All components in one file. |
| `tests/test_crm_copy_agent.py` | Unit tests for all components. |
| `tests/conftest.py` | Add shared fixtures for copy agent tests. |

## Task 1: CrmConnection Class

**Files:**
- Create: `crm-copy-agent.py`
- Create: `tests/test_crm_copy_agent.py`
- Modify: `tests/conftest.py`

- [ ] **Step 1: Add conftest fixtures for the copy agent**

  **File:** `tests/conftest.py`
  Add after existing imports:
  ```python
  FAKE_SOURCE_CRM = "https://source.crm.dynamics.com"
  FAKE_TARGET_CRM = "https://target.crm.dynamics.com"
  ```

  Add a new fixture:
  ```python
  @pytest.fixture
  def mock_env_vars():
      """Set fake env vars for copy agent config."""
      import os
      env_patch = {
          "SOURCE_TENANT_ID": "src-tenant",
          "SOURCE_CLIENT_ID": "src-client",
          "SOURCE_CLIENT_SECRET": "src-secret",
          "SOURCE_CRM_URL": FAKE_SOURCE_CRM,
          "TARGET_TENANT_ID": "tgt-tenant",
          "TARGET_CLIENT_ID": "tgt-client",
          "TARGET_CLIENT_SECRET": "tgt-secret",
          "TARGET_CRM_URL": FAKE_TARGET_CRM,
      }
      with patch.dict(os.environ, env_patch, clear=False):
          yield
  ```

- [ ] **Step 2: Write failing test for CrmConnection init and auth**

  **File:** `tests/test_crm_copy_agent.py`
  ```python
  import pytest
  from unittest.mock import patch, MagicMock
  from conftest import MockResponse, FAKE_TOKEN, FAKE_SOURCE_CRM, FAKE_TARGET_CRM
  from crm_copy_agent import CrmConnection, AuthError

  class TestCrmConnection:
      def test_init_from_env_source(self, mock_env_vars):
          conn = CrmConnection.from_env("SOURCE")
          assert conn.crm_url == FAKE_SOURCE_CRM
          assert conn.tenant_id == "src-tenant"

      def test_init_from_env_target(self, mock_env_vars):
          conn = CrmConnection.from_env("TARGET")
          assert conn.crm_url == FAKE_TARGET_CRM

      def test_init_missing_env_raises(self):
          import os
          with patch.dict(os.environ, {}, clear=True):
              with pytest.raises(ValueError, match="SOURCE_TENANT_ID"):
                  CrmConnection.from_env("SOURCE")

      def test_get_token_caches(self, mock_env_vars):
          conn = CrmConnection.from_env("SOURCE")
          with patch("crm_copy_agent.ConfidentialClientApplication") as MockCCA:
              mock_app = MagicMock()
              mock_app.acquire_token_for_client.return_value = {"access_token": "tok-1"}
              MockCCA.return_value = mock_app
              token1 = conn._get_token()
              token2 = conn._get_token()
              assert token1 == "tok-1"
              assert token2 == "tok-1"
              mock_app.acquire_token_for_client.assert_called_once()

      def test_get_token_failure_raises(self, mock_env_vars):
          conn = CrmConnection.from_env("SOURCE")
          with patch("crm_copy_agent.ConfidentialClientApplication") as MockCCA:
              mock_app = MagicMock()
              mock_app.acquire_token_for_client.return_value = {"error_description": "bad creds"}
              MockCCA.return_value = mock_app
              with pytest.raises(AuthError):
                  conn._get_token()
  ```

- [ ] **Step 3: Run test to verify it fails**
  Run: `pytest tests/test_crm_copy_agent.py::TestCrmConnection -v`
  Expected: FAIL (module not found, class not defined)

- [ ] **Step 4: Write minimal CrmConnection implementation**

  **File:** `crm-copy-agent.py` (at top, after imports)
  ```python
  import os
  import json
  import time
  import requests
  from typing import List, Dict, Any, Optional, Tuple
  from urllib.parse import quote
  from msal import ConfidentialClientApplication


  class AuthError(Exception):
      pass


  class CrmConnection:
      """Manages auth + HTTP requests for one CRM environment."""

      def __init__(self, tenant_id: str, client_id: str, client_secret: str, crm_url: str):
          self.tenant_id = tenant_id
          self.client_id = client_id
          self.client_secret = client_secret
          self.crm_url = crm_url.rstrip("/")
          self._token: Optional[str] = None

      @classmethod
      def from_env(cls, prefix: str) -> "CrmConnection":
          tenant = os.environ.get(f"{prefix}_TENANT_ID")
          client = os.environ.get(f"{prefix}_CLIENT_ID")
          secret = os.environ.get(f"{prefix}_CLIENT_SECRET")
          url = os.environ.get(f"{prefix}_CRM_URL")
          missing = [k for k, v in [("TENANT_ID", tenant), ("CLIENT_ID", client),
                                    ("CLIENT_SECRET", secret), ("CRM_URL", url)] if not v]
          if missing:
              raise ValueError(f"Missing env vars: {[prefix + '_' + m for m in missing]}")
          return cls(tenant, client, secret, url)

      def _get_token(self) -> str:
          if self._token:
              return self._token
          authority = f"https://login.microsoftonline.com/{self.tenant_id}"
          app = ConfidentialClientApplication(
              self.client_id, client_credential=self.client_secret, authority=authority
          )
          result = app.acquire_token_for_client(scopes=[f"{self.crm_url}/.default"])
          if "access_token" in result:
              self._token = result["access_token"]
              return self._token
          raise AuthError(f"Token acquisition failed: {result.get('error_description')}")

      def _headers(self) -> Dict[str, str]:
          return {
              "Authorization": f"Bearer {self._get_token()}",
              "OData-MaxVersion": "4.0",
              "OData-Version": "4.0",
              "Accept": "application/json",
              "Content-Type": "application/json; charset=utf-8",
          }

      def _request(self, method: str, path: str, data: Optional[Dict] = None) -> Any:
          url = f"{self.crm_url}/api/data/v9.2/{path}"
          resp = requests.request(method, url, headers=self._headers(), json=data)
          resp.raise_for_status()
          return resp.json() if resp.text else None
  ```

- [ ] **Step 5: Run test to verify it passes**
  Run: `pytest tests/test_crm_copy_agent.py::TestCrmConnection -v`
  Expected: all PASS

- [ ] **Step 6: Add query/gRUD methods to CrmConnection**

  Add these methods to the `CrmConnection` class:

  ```python
      def get_metadata(self, entity_name: str) -> Dict[str, Any]:
          path = (
              f"EntityDefinitions(LogicalName='{entity_name}')"
              f"?$expand=Attributes($select=LogicalName,AttributeType),"
              f"ManyToOneRelationships($select=ReferencingAttribute,ReferencedEntity)"
          )
          data = self._request("GET", path)
          fk_map = {}
          for rel in data.get("ManyToOneRelationships", []):
              attr = rel.get("ReferencingAttribute")
              target = rel.get("ReferencedEntity")
              if attr and target:
                  fk_map.setdefault(attr, []).append(target)
          data["resolved_fks"] = fk_map
          return data

      def query_all(self, entity_set: str, select: Optional[str] = None,
                    filter: Optional[str] = None) -> List[Dict[str, Any]]:
          records = []
          top = 5000
          skip = 0
          while True:
              params = [f"$top={top}", f"$skip={skip}"]
              if select:
                  params.append(f"$select={select}")
              if filter:
                  params.append(f"$filter={filter}")
              path = f"{entity_set}?" + "&".join(params)
              result = self._request("GET", path)
              batch = result.get("value", [])
              records.extend(batch)
              if len(batch) < top:
                  break
              skip += top
          return records

      def create_multiple(self, entity_set: str, schema_name: str,
                          targets: List[Dict[str, Any]]) -> Dict[str, Any]:
          path = f"{entity_set}/Microsoft.Dynamics.CRM.CreateMultiple"
          for t in targets:
              t["@odata.type"] = f"Microsoft.Dynamics.CRM.{schema_name}"
          return self._request("POST", path, data={"Targets": targets})

      def submit_bulk_delete(self, entity_logical_name: str) -> Dict[str, Any]:
          query = {
              "QuerySet": [{
                  "@odata.type": "#Microsoft.Dynamics.CRM.QueryExpression",
                  "EntityName": entity_logical_name,
                  "ColumnSet": {"AllColumns": False, "Columns": []},
                  "Criteria": {
                      "FilterOperator": 0,
                      "Conditions": [],
                  },
                  "Distinct": False,
                  "IsQuickFindFilter": False,
                  "PageInfo": {"ReturnTotalRecordCountOnly": False, "Count": 0, "PageNumber": 0},
              }],
              "JobName": f"Truncate {entity_logical_name} via copy agent",
              "SendEmailNotification": False,
              "RunNow": True,
          }
          path = "BulkDelete"
          return self._request("POST", path, data=query)

      def poll_bulk_delete(self, job_id: str, timeout_sec: int = 300) -> Dict[str, Any]:
          start = time.time()
          while True:
              result = self._request("GET", f"asyncoperations({job_id})")
              status = result.get("statuscode")
              if status == 30:
                  return result
              if status in (31, 32):
                  raise Exception(f"BulkDelete job failed: {result.get('message')}")
              if time.time() - start > timeout_sec:
                  raise TimeoutError("BulkDelete job timed out")
              time.sleep(10)

      def get_entity_set_name(self, entity_logical_name: str) -> str:
          path = f"EntityDefinitions(LogicalName='{entity_logical_name}')?$select=EntitySetName"
          data = self._request("GET", path)
          return data.get("EntitySetName", entity_logical_name + "s")

      def get_schema_name(self, entity_logical_name: str) -> str:
          path = f"EntityDefinitions(LogicalName='{entity_logical_name}')?$select=SchemaName"
          data = self._request("GET", path)
          return data.get("SchemaName", entity_logical_name)

      def get_primary_key(self, entity_logical_name: str) -> str:
          path = (
              f"EntityDefinitions(LogicalName='{entity_logical_name}')"
              f"?$expand=Keys($select=LogicalName;$top=1)"
          )
          data = self._request("GET", path)
          attrs = data.get("Attributes", [])
          for attr in attrs:
              if attr.get("AttributeType") == "PrimaryId":
                  return attr["LogicalName"]
          return entity_logical_name + "id"
  ```

- [ ] **Step 7: Write tests for query_all, create_multiple, bulk_delete**

  ```python
  class TestCrmConnectionMethods:
      def test_query_all_paginates(self, mock_env_vars):
          conn = CrmConnection.from_env("SOURCE")
          with patch.object(conn, "_request") as mock_req:
              mock_req.side_effect = [
                  {"value": [{"id": i} for i in range(5000)]},
                  {"value": [{"id": 5000}]},
              ]
              result = conn.query_all("accounts", select="id")
              assert len(result) == 5001
              assert mock_req.call_count == 2

      def test_create_multiple_sets_odata_type(self, mock_env_vars):
          conn = CrmConnection.from_env("SOURCE")
          with patch.object(conn, "_request") as mock_req:
              mock_req.return_value = {"Status": "OK"}
              targets = [{"name": "Acme"}]
              conn.create_multiple("accounts", "Account", targets)
              assert targets[0]["@odata.type"] == "Microsoft.Dynamics.CRM.Account"

      def test_create_multiple_returns_result(self, mock_env_vars):
          conn = CrmConnection.from_env("SOURCE")
          with patch.object(conn, "_request") as mock_req:
              mock_req.return_value = {"Status": "OK"}
              result = conn.create_multiple("contacts", "Contact", [{"fullname": "Bob"}])
              assert result["Status"] == "OK"

      def test_submit_bulk_delete(self, mock_env_vars):
          conn = CrmConnection.from_env("TARGET")
          with patch.object(conn, "_request") as mock_req:
              mock_req.return_value = {"BulkDeleteId": "job-1"}
              result = conn.submit_bulk_delete("account")
              assert result["BulkDeleteId"] == "job-1"

      def test_get_primary_key(self, mock_env_vars):
          conn = CrmConnection.from_env("SOURCE")
          with patch.object(conn, "_request") as mock_req:
              mock_req.return_value = {
                  "Attributes": [
                      {"LogicalName": "accountid", "AttributeType": "PrimaryId"},
                      {"LogicalName": "name", "AttributeType": "String"},
                  ]
              }
              assert conn.get_primary_key("account") == "accountid"
  ```

- [ ] **Step 8: Run tests**
  Run: `pytest tests/test_crm_copy_agent.py::TestCrmConnectionMethods -v`
  Expected: all PASS

- [ ] **Step 9: Commit**
  ```bash
  git add crm_copy_agent.py tests/test_crm_copy_agent.py tests/conftest.py
  git commit -m "feat: add CrmConnection class with query, create_multiple, bulk_delete"
  ```

## Task 2: EntityDependencyResolver

**Files:**
- Modify: `crm-copy-agent.py`

- [ ] **Step 1: Write failing tests**

  ```python
  from crm_copy_agent import EntityDependencyResolver

  class TestEntityDependencyResolver:
      def test_topological_sort_simple(self):
          metadata = {
              "contact": {"ManyToOneRelationships": [], "IsCustomEntity": False},
              "account": {
                  "ManyToOneRelationships": [
                      {"ReferencingAttribute": "primarycontactid", "ReferencedEntity": "contact"},
                  ],
                  "IsCustomEntity": False,
              },
          }
          resolver = EntityDependencyResolver(metadata)
          forward = resolver.forward_order
          reverse = resolver.reverse_order
          assert forward.index("contact") < forward.index("account")
          assert reverse.index("account") < reverse.index("contact")

      def test_skip_always_blocked(self):
          metadata = {
              "annotation": {"ManyToOneRelationships": [], "IsCustomEntity": False},
              "account": {"ManyToOneRelationships": [], "IsCustomEntity": False},
          }
          resolver = EntityDependencyResolver(metadata)
          assert "annotation" not in resolver.forward_order
          assert "account" in resolver.forward_order

      def test_custom_entities_included_by_default(self):
          metadata = {
              "new_widget": {"ManyToOneRelationships": [], "IsCustomEntity": True},
          }
          resolver = EntityDependencyResolver(metadata)
          assert "new_widget" in resolver.forward_order

      def test_non_custom_excluded_without_allowlist(self):
          metadata = {
              "account": {"ManyToOneRelationships": [], "IsCustomEntity": False},
          }
          resolver = EntityDependencyResolver(metadata)
          assert "account" not in resolver.forward_order

      def test_allowlist_includes_standard_entities(self):
          metadata = {
              "account": {"ManyToOneRelationships": [], "IsCustomEntity": False},
              "contact": {"ManyToOneRelationships": [], "IsCustomEntity": False},
          }
          resolver = EntityDependencyResolver(metadata, allowlist=["account"])
          assert "account" in resolver.forward_order
          assert "contact" not in resolver.forward_order

      def test_cycle_handling(self):
          metadata = {
              "a": {
                  "ManyToOneRelationships": [
                      {"ReferencingAttribute": "b_ref", "ReferencedEntity": "b"},
                  ],
                  "IsCustomEntity": True,
              },
              "b": {
                  "ManyToOneRelationships": [
                      {"ReferencingAttribute": "a_ref", "ReferencedEntity": "a"},
                  ],
                  "IsCustomEntity": True,
              },
          }
          resolver = EntityDependencyResolver(metadata)
          assert len(resolver.forward_order) == 2

      def test_forward_and_reverse_are_opposite(self):
          metadata = {
              "a": {"ManyToOneRelationships": [], "IsCustomEntity": True},
              "b": {
                  "ManyToOneRelationships": [
                      {"ReferencingAttribute": "a_ref", "ReferencedEntity": "a"},
                  ],
                  "IsCustomEntity": True,
              },
              "c": {
                  "ManyToOneRelationships": [
                      {"ReferencingAttribute": "b_ref", "ReferencedEntity": "b"},
                  ],
                  "IsCustomEntity": True,
              },
          }
          resolver = EntityDependencyResolver(metadata)
          assert resolver.forward_order == ["a", "b", "c"]
          assert resolver.reverse_order == ["c", "b", "a"]
  ```

- [ ] **Step 2: Run to verify failure**
  Run: `pytest tests/test_crm_copy_agent.py::TestEntityDependencyResolver -v`
  Expected: FAIL (class not defined)

- [ ] **Step 3: Implement EntityDependencyResolver**

  ```python
  class EntityDependencyResolver:
      ALWAYS_BLOCKED = {"annotation", "principalobjectaccess", "queueitem"}

      def __init__(self, entities_metadata: Dict[str, Dict],
                   allowlist: Optional[List[str]] = None,
                   blocklist: Optional[List[str]] = None):
          self._metadata = entities_metadata
          self._allowlist = set(allowlist or [])
          self._blocklist = set(blocklist or [])
          self.forward_order: List[str] = []
          self.reverse_order: List[str] = []
          self._resolve()

      def _is_included(self, name: str) -> bool:
          if name in self.ALWAYS_BLOCKED:
              return False
          if name in self._blocklist:
              return False
          meta = self._metadata.get(name, {})
          if meta.get("IsCustomEntity"):
              return True
          return name in self._allowlist

      def _resolve(self):
          included = [n for n in self._metadata if self._is_included(n)]
          deps = {n: [] for n in included}
          for name in included:
              meta = self._metadata.get(name, {})
              for rel in meta.get("ManyToOneRelationships", []):
                  parent = rel.get("ReferencedEntity")
                  if parent in included:
                      deps[name].append(parent)

          visited = set()
          result = []

          def _dfs(node, path):
              if node in visited:
                  return
              if node in path:
                  return
              path.add(node)
              for parent in deps.get(node, []):
                  _dfs(parent, path)
              path.remove(node)
              visited.add(node)
              result.append(node)

          for name in included:
              if name not in visited:
                  _dfs(name, set())

          self.forward_order = result
          self.reverse_order = list(reversed(result))
  ```

- [ ] **Step 4: Run tests to verify pass**
  Run: `pytest tests/test_crm_copy_agent.py::TestEntityDependencyResolver -v`
  Expected: all PASS

- [ ] **Step 5: Commit**
  ```bash
  git add crm_copy_agent.py tests/test_crm_copy_agent.py
  git commit -m "feat: add EntityDependencyResolver with topological sort"
  ```

## Task 3: AnchorMapper

**Files:**
- Modify: `crm-copy-agent.py`
- Modify: `tests/test_crm_copy_agent.py`

- [ ] **Step 1: Write failing tests**

  ```python
  from crm_copy_agent import AnchorMapper

  class TestAnchorMapper:
      def test_builds_guid_map(self, mock_env_vars):
          source = CrmConnection.from_env("SOURCE")
          target = CrmConnection.from_env("TARGET")
          config = {
              "organization": {
                  "source_filter": None,
                  "target_filter": None,
                  "pk": "organizationid",
              },
          }
          with patch.object(source, "query_all") as mock_src:
              mock_src.return_value = [{"organizationid": "src-org-guid", "name": "Org1"}]
              with patch.object(target, "query_all") as mock_tgt:
                  mock_tgt.return_value = [{"organizationid": "tgt-org-guid", "name": "Org1"}]
                  mapper = AnchorMapper(source, target, config)
                  assert mapper.lookup("src-org-guid") == "tgt-org-guid"
                  assert mapper.lookup("non-existent") is None

      def test_multiple_anchors(self, mock_env_vars):
          source = CrmConnection.from_env("SOURCE")
          target = CrmConnection.from_env("TARGET")
          config = {
              "organization": {"source_filter": None, "target_filter": None, "pk": "organizationid"},
              "businessunit": {
                  "source_filter": "parentbusinessunitid eq null",
                  "target_filter": "parentbusinessunitid eq null",
                  "pk": "businessunitid",
              },
          }
          with patch.object(source, "query_all") as mock_src:
              mock_src.side_effect = [
                  [{"organizationid": "src-org"}],
                  [{"businessunitid": "src-bu"}],
              ]
              with patch.object(target, "query_all") as mock_tgt:
                  mock_tgt.side_effect = [
                      [{"organizationid": "tgt-org"}],
                      [{"businessunitid": "tgt-bu"}],
                  ]
                  mapper = AnchorMapper(source, target, config)
                  assert mapper.lookup("src-org") == "tgt-org"
                  assert mapper.lookup("src-bu") == "tgt-bu"

      def test_remap_fk_fields(self, mock_env_vars):
          source = CrmConnection.from_env("SOURCE")
          target = CrmConnection.from_env("TARGET")
          config = {
              "organization": {"source_filter": None, "target_filter": None, "pk": "organizationid"},
          }
          with patch.object(source, "query_all") as mock_src:
              mock_src.return_value = [{"organizationid": "src-org"}]
              with patch.object(target, "query_all") as mock_tgt:
                  mock_tgt.return_value = [{"organizationid": "tgt-org"}]
                  mapper = AnchorMapper(source, target, config)
                  metadata = {
                      "resolved_fks": {
                          "organizationid": ["organization"],
                      }
                  }
                  record = {"name": "Test", "organizationid": "src-org"}
                  mapper.remap(record, metadata)
                  assert record["organizationid"] == "tgt-org"
                  assert record["name"] == "Test"

      def test_remap_only_matching_fks(self, mock_env_vars):
          source = CrmConnection.from_env("SOURCE")
          target = CrmConnection.from_env("TARGET")
          config = {
              "organization": {"source_filter": None, "target_filter": None, "pk": "organizationid"},
          }
          with patch.object(source, "query_all") as mock_src:
              mock_src.return_value = [{"organizationid": "src-org"}]
              with patch.object(target, "query_all") as mock_tgt:
                  mock_tgt.return_value = [{"organizationid": "tgt-org"}]
                  mapper = AnchorMapper(source, target, config)
                  metadata = {"resolved_fks": {}}
                  record = {"name": "Test", "ownerid": "some-guid"}
                  mapper.remap(record, metadata)
                  assert record["ownerid"] == "some-guid"
  ```

- [ ] **Step 2: Run to verify failure**
  Run: `pytest tests/test_crm_copy_agent.py::TestAnchorMapper -v`
  Expected: FAIL

- [ ] **Step 3: Implement AnchorMapper**

  ```python
  class AnchorMapper:
      def __init__(self, source: CrmConnection, target: CrmConnection,
                   config: Dict[str, Dict]):
          self._guid_map: Dict[str, str] = {}
          self._anchor_entities: set = set()
          for entity_name, cfg in config.items():
              self._anchor_entities.add(entity_name)
              src_records = source.query_all(
                  source.get_entity_set_name(entity_name),
                  select=cfg["pk"],
                  filter=cfg.get("source_filter"),
              )
              tgt_records = target.query_all(
                  target.get_entity_set_name(entity_name),
                  select=cfg["pk"],
                  filter=cfg.get("target_filter"),
              )
              pk = cfg["pk"]
              src_lookup = {r[pk]: r for r in src_records}
              tgt_lookup = {r[pk]: r for r in tgt_records}
              for src_guid in src_lookup:
                  if src_guid in tgt_lookup:
                      self._guid_map[src_guid] = src_guid
                  else:
                      src_name = src_lookup[src_guid].get("name", "")
                      if len(tgt_records) == 1:
                          self._guid_map[src_guid] = tgt_records[0][pk]
                      else:
                          raise ValueError(
                              f"Cannot map {entity_name} GUID {src_guid} "
                              f"('{src_name}') — found {len(tgt_records)} target candidates"
                          )

      def lookup(self, source_guid: str) -> Optional[str]:
          return self._guid_map.get(source_guid)

      def is_anchor_entity(self, entity_name: str) -> bool:
          return entity_name in self._anchor_entities

      def remap(self, record: Dict[str, Any], entity_metadata: Dict[str, Any]):
          fk_map = entity_metadata.get("resolved_fks", {})
          for fk_field, referenced_entities in fk_map.items():
              if any(e in self._anchor_entities for e in referenced_entities):
                  src_val = record.get(fk_field)
                  if src_val and src_val in self._guid_map:
                      record[fk_field] = self._guid_map[src_val]
  ```

- [ ] **Step 4: Run tests to verify pass**
  Run: `pytest tests/test_crm_copy_agent.py::TestAnchorMapper -v`
  Expected: all PASS

- [ ] **Step 5: Commit**
  ```bash
  git add crm_copy_agent.py tests/test_crm_copy_agent.py
  git commit -m "feat: add AnchorMapper for source→target GUID remapping"
  ```

## Task 4: PiiMasker (Dual Mode — Static + Fake)

**Files:**
- Modify: `crm-copy-agent.py`
- Modify: `tests/test_crm_copy_agent.py`

- [ ] **Step 1: Write failing tests**

  ```python
  from crm_copy_agent import PiiMasker, MaskMode

  class TestPiiMasker:
      def test_loads_fields_from_markdown(self):
          content = """# PII Fields
          - contact:emailaddress1
          - contact:telephone1
          - account:telephone1
          """
          masker = PiiMasker(content, MaskMode.STAR)
          assert ("contact", "emailaddress1") in masker.fields
          assert ("contact", "telephone1") in masker.fields
          assert ("account", "telephone1") in masker.fields

      def test_empty_content(self):
          masker = PiiMasker("", MaskMode.STAR)
          assert masker.fields == set()

      def test_skips_invalid_lines(self):
          content = """# header
          - contact:emailaddress1
          invalid line
          - justonefield
          """
          masker = PiiMasker(content, MaskMode.STAR)
          assert len(masker.fields) == 1

      # --- Star mode tests ---

      def test_star_mask_email(self):
          masker = PiiMasker("- contact:emailaddress1", MaskMode.STAR)
          assert masker.mask("john.doe@gmail.com") == "j***@gmail.com"
          assert masker.mask("a@b.co") == "a***@b.co"
          assert masker.mask("no-at-sign") == "n***"

      def test_star_mask_phone(self):
          masker = PiiMasker("- contact:telephone1", MaskMode.STAR)
          assert masker.mask("0412345678") == "041*******"
          assert masker.mask("12345") == "12***"
          assert masker.mask("") == ""

      def test_star_mask_name(self):
          masker = PiiMasker("- contact:firstname", MaskMode.STAR)
          assert masker.mask("John") == "J***"
          assert masker.mask("A") == "A***"

      def test_star_mask_address(self):
          masker = PiiMasker("- account:address1_line1", MaskMode.STAR)
          assert masker.mask("123 Main Street") == "123***"
          assert masker.mask("AB") == "AB***"

      def test_star_masks_field_if_in_list(self):
          masker = PiiMasker("- contact:emailaddress1", MaskMode.STAR)
          record = {"fullname": "John Doe", "emailaddress1": "john@test.com"}
          result = masker.apply("contact", record)
          assert result["emailaddress1"] == "j***@test.com"
          assert result["fullname"] == "John Doe"

      def test_noop_if_no_match(self):
          masker = PiiMasker("- contact:emailaddress1", MaskMode.STAR)
          record = {"fullname": "John"}
          result = masker.apply("contact", record)
          assert result == record

      # --- Fake mode tests ---

      def test_fake_mask_email(self):
          masker = PiiMasker("- contact:emailaddress1", MaskMode.FAKE)
          result = masker.mask("john.doe@gmail.com")
          assert "@" in result
          assert result != "john.doe@gmail.com"

      def test_fake_mask_phone(self):
          masker = PiiMasker("- contact:telephone1", MaskMode.FAKE)
          result = masker.mask("0412345678")
          assert any(c.isdigit() for c in result)
          assert result != "0412345678"

      def test_fake_mask_name(self):
          masker = PiiMasker("- contact:firstname", MaskMode.FAKE)
          result = masker.mask("John")
          assert result != "John"
          assert len(result) > 0

      def test_fake_mask_non_empty_string(self):
          masker = PiiMasker("- contact:somefield", MaskMode.FAKE)
          assert len(masker.mask("hello")) > 0

      def test_fake_apply_replaces_all_pii_fields(self):
          masker = PiiMasker("- contact:emailaddress1\n- contact:firstname", MaskMode.FAKE)
          record = {"emailaddress1": "john@test.com", "firstname": "John", "fullname": "John Doe"}
          result = masker.apply("contact", record)
          assert result["emailaddress1"] != "john@test.com"
          assert result["firstname"] != "John"
          assert result["fullname"] == "John Doe"
  ```

- [ ] **Step 2: Run to verify failure**
  Run: `pytest tests/test_crm_copy_agent.py::TestPiiMasker -v`
  Expected: FAIL

- [ ] **Step 3: Add faker to project**

  Run:
  ```bash
  grep -q "faker" requirements.txt 2>/dev/null || echo "faker>=22.0.0" >> requirements.txt
  pip install faker
  ```

  If no `requirements.txt` exists, install directly:
  ```bash
  pip install faker
  ```

- [ ] **Step 4: Implement PiiMasker with dual mode**

  ```python
  import re
  import enum
  from faker import Faker

  class MaskMode(enum.Enum):
      STAR = "star"
      FAKE = "fake"

  class PiiMasker:
      EMAIL_PATTERN = re.compile(r".+@.+")

      def __init__(self, markdown_content: str, mode: MaskMode = MaskMode.STAR):
          self.mode = mode
          self.fields: set = set()
          self._fake = Faker() if mode == MaskMode.FAKE else None
          self._parse(markdown_content)

      def _parse(self, content: str):
          for line in content.strip().splitlines():
              stripped = line.strip()
              if stripped.startswith("- ") and ":" in stripped:
                  parts = stripped[2:].split(":", 1)
                  if len(parts) == 2 and parts[0] and parts[1]:
                      self.fields.add((parts[0].strip(), parts[1].strip()))

      def _mask_star(self, value: str) -> str:
          if not value:
              return value
          if self.EMAIL_PATTERN.match(value):
              local, domain = value.split("@", 1)
              return local[0] + "***@" + domain if local else "***@" + domain
          if value.isdigit() and len(value) >= 4:
              return value[:3] + "*" * (len(value) - 3)
          if len(value) >= 2:
              return value[:2] + "***"
          return value[0] + "***" if value else value

      def _mask_fake(self, value: str) -> str:
          if not value:
              return value
          if self.EMAIL_PATTERN.match(value):
              return self._fake.email()
          if value.isdigit() and len(value) >= 7:
              return self._fake.phone_number()
          return self._fake.first_name()

      def mask(self, value: str) -> str:
          if self.mode == MaskMode.FAKE:
              return self._mask_fake(value)
          return self._mask_star(value)

      def apply(self, entity_name: str, record: Dict[str, Any]) -> Dict[str, Any]:
          for field_name, value in record.items():
              if value and (entity_name, field_name) in self.fields:
                  record[field_name] = self.mask(str(value))
          return record
  ```

- [ ] **Step 5: Run tests to verify pass**
  Run: `pytest tests/test_crm_copy_agent.py::TestPiiMasker -v`
  Expected: all PASS

- [ ] **Step 6: Commit**
  ```bash
  git add crm_copy_agent.py tests/test_crm_copy_agent.py
  git commit -m "feat: add PiiMasker with MaskMode.STAR and MaskMode.FAKE"
  ```

## Task 5: CopyOrchestrator

**Files:**
- Modify: `crm-copy-agent.py`
- Modify: `tests/test_crm_copy_agent.py`

- [ ] **Step 1: Write failing tests for truncation**

  ```python
  from crm_copy_agent import CopyOrchestrator

  class TestCopyOrchestrator:
      def test_truncate_skips_anchors(self, mock_env_vars):
          source = CrmConnection.from_env("SOURCE")
          target = CrmConnection.from_env("TARGET")
          resolver = EntityDependencyResolver({
              "account": {"ManyToOneRelationships": [], "IsCustomEntity": False},
              "contact": {"ManyToOneRelationships": [], "IsCustomEntity": False},
          }, allowlist=["account", "contact"])
          mapper = MagicMock()
          mapper.is_anchor_entity.return_value = True
          orch = CopyOrchestrator(source, target, resolver, mapper)
          with patch.object(target, "submit_bulk_delete") as mock_bd, \
               patch.object(target, "poll_bulk_delete"):
              orch.truncate_target()
              mock_bd.assert_not_called()

      def test_truncate_calls_bulk_delete(self, mock_env_vars):
          source = CrmConnection.from_env("SOURCE")
          target = CrmConnection.from_env("TARGET")
          resolver = EntityDependencyResolver({
              "contact": {"ManyToOneRelationships": [], "IsCustomEntity": True},
          })
          mapper = MagicMock()
          mapper.is_anchor_entity.return_value = False
          orch = CopyOrchestrator(source, target, resolver, mapper)
          with patch.object(target, "submit_bulk_delete") as mock_bd, \
               patch.object(target, "poll_bulk_delete") as mock_poll:
              mock_bd.return_value = {"BulkDeleteId": "job-1"}
              orch.truncate_target()
              mock_bd.assert_called_once_with("contact")
              mock_poll.assert_called_once_with("job-1")
  ```

- [ ] **Step 2: Write failing tests for copy entity**

  ```python
      def test_copy_entity(self, mock_env_vars):
          source = CrmConnection.from_env("SOURCE")
          target = CrmConnection.from_env("TARGET")
          resolver = EntityDependencyResolver({
              "contact": {"ManyToOneRelationships": [], "IsCustomEntity": True},
          })
          mapper = MagicMock()
          mapper.is_anchor_entity.return_value = False
          orch = CopyOrchestrator(source, target, resolver, mapper)
          with patch.object(source, "query_all") as mock_query, \
               patch.object(target, "create_multiple") as mock_create, \
               patch.object(source, "get_metadata") as mock_meta, \
               patch.object(source, "get_entity_set_name") as mock_set, \
               patch.object(source, "get_schema_name") as mock_schema, \
               patch.object(source, "get_primary_key") as mock_pk:
              mock_query.return_value = [
                  {"contactid": "c1", "fullname": "Alice", "emailaddress1": "alice@test.com"},
                  {"contactid": "c2", "fullname": "Bob"},
              ]
              mock_meta.return_value = {"resolved_fks": {}}
              mock_set.return_value = "contacts"
              mock_schema.return_value = "Contact"
              mock_pk.return_value = "contactid"
              orch.copy_entity("contact")
              mock_create.assert_called_once()
              targets = mock_create.call_args[0][2]
              assert len(targets) == 2
              assert targets[0]["contactid"] == "c1"

      def test_copy_entity_skips_anchors(self, mock_env_vars):
          source = CrmConnection.from_env("SOURCE")
          target = CrmConnection.from_env("TARGET")
          resolver = EntityDependencyResolver({
              "organization": {"ManyToOneRelationships": [], "IsCustomEntity": False},
          }, allowlist=["organization"])
          mapper = MagicMock()
          mapper.is_anchor_entity.return_value = True
          orch = CopyOrchestrator(source, target, resolver, mapper)
          records = []
          with patch.object(source, "query_all") as mock_query:
              orch.copy_entity("organization")
              mock_query.assert_not_called()
  ```

- [ ] **Step 3: Run to verify failure**
  Run: `pytest tests/test_crm_copy_agent.py::TestCopyOrchestrator -v`
  Expected: FAIL

- [ ] **Step 4: Implement CopyOrchestrator**

  ```python
  class CopyOrchestrator:
      def __init__(self, source: CrmConnection, target: CrmConnection,
                   resolver: EntityDependencyResolver, mapper: AnchorMapper,
                   pii_masker: Optional[PiiMasker] = None):
          self.source = source
          self.target = target
          self.resolver = resolver
          self.mapper = mapper
          self.pii_masker = pii_masker

      def truncate_target(self):
          for entity_name in self.resolver.reverse_order:
              if self.mapper.is_anchor_entity(entity_name):
                  print(f"  Skipping truncation for anchor: {entity_name}")
                  continue
              print(f"  Truncating: {entity_name}")
              try:
                  result = self.target.submit_bulk_delete(entity_name)
                  job_id = result.get("BulkDeleteId")
                  if job_id:
                      self.target.poll_bulk_delete(job_id)
                      print(f"    Done.")
              except Exception as e:
                  print(f"    Truncation failed (continuing): {e}")

      def copy_entity(self, entity_name: str):
          if self.mapper.is_anchor_entity(entity_name):
              print(f"  Skipping copy for anchor: {entity_name}")
              return
          entity_set = self.source.get_entity_set_name(entity_name)
          schema = self.source.get_schema_name(entity_name)
          pk = self.source.get_primary_key(entity_name)
          metadata = self.source.get_metadata(entity_name)
          records = self.source.query_all(entity_set)
          if not records:
              print(f"  No records to copy for: {entity_name}")
              return
          batch_size = 1000
          for i in range(0, len(records), batch_size):
              batch = records[i:i + batch_size]
              prepared = []
              for record in batch:
                  rec = dict(record)
                  if self.pii_masker:
                      rec = self.pii_masker.apply(entity_name, rec)
                  self.mapper.remap(rec, metadata)
                  prepared.append(rec)
              try:
                  self.target.create_multiple(entity_set, schema, prepared)
                  print(f"    Copied {len(prepared)} records")
              except Exception as e:
                  print(f"    Batch failed, falling back to individual: {e}")
                  for rec in prepared:
                      try:
                          single_pk = rec.get(pk)
                          if single_pk:
                              self.target._request(
                                  "POST", entity_set, data=rec
                              )
                      except Exception as e2:
                          print(f"      Failed record {rec.get(pk, '?')}: {e2}")

      def run(self):
          print("Starting CRM copy...")
          for entity_name in self.resolver.forward_order:
              print(f"Copying: {entity_name}")
              self.copy_entity(entity_name)
          print("Copy complete.")

      def reassign_roles(self):
          print("Reassigning role-to-user associations...")
          try:
              users = self.source.query_all("systemusers", select="systemuserid")
              for user in users:
                  src_user_id = user["systemuserid"]
                  roles_path = f"systemusers({src_user_id})/systemuserroles_association"
                  assigned = self.source._request("GET", roles_path)
                  role_ids = [r["roleid"] for r in assigned.get("value", []) if "roleid" in r]
                  if not role_ids:
                      continue
                  target_user_id = self.mapper.lookup(src_user_id) or src_user_id
                  for role_id in role_ids:
                      mapped_role = self.mapper.lookup(role_id) or role_id
                      target_path = (
                          f"systemusers({target_user_id})"
                          f"/systemuserroles_association/$ref"
                      )
                      body = {
                          "@odata.id": f"{self.target.crm_url}/api/data/v9.2/roles({mapped_role})"
                      }
                      try:
                          self.target._request("POST", target_path, data=body)
                      except Exception as e:
                          print(f"    Failed role assign user={src_user_id} role={role_id}: {e}")
              print("  Role reassignment done.")
          except Exception as e:
              print(f"  Role reassignment failed: {e}")
  ```

- [ ] **Step 5: Run tests to verify pass**
  Run: `pytest tests/test_crm_copy_agent.py::TestCopyOrchestrator -v`
  Expected: all PASS

- [ ] **Step 6: Commit**
  ```bash
  git add crm_copy_agent.py tests/test_crm_copy_agent.py
  git commit -m "feat: add CopyOrchestrator with truncate, copy, role reassignment"
  ```

## Task 6: CLI Entry Point and PII File Loading

**Files:**
- Modify: `crm-copy-agent.py`
- Modify: `tests/test_crm_copy_agent.py`

- [ ] **Step 1: Write failing test for main**

  ```python
  from crm_copy_agent import main, load_pii_file
  from unittest.mock import patch, MagicMock
  import tempfile
  import os

  class TestMain:
      def test_load_pii_file_exists(self):
          with tempfile.NamedTemporaryFile(mode="w", suffix=".md", delete=False) as f:
              f.write("- contact:emailaddress1\n")
              fname = f.name
          try:
              content = load_pii_file(fname)
              assert "contact:emailaddress1" in content
          finally:
              os.unlink(fname)

      def test_load_pii_file_not_found(self):
          assert load_pii_file("/nonexistent/path.md") is None

      def test_main_runs_full_flow(self, mock_env_vars):
          with patch("crm_copy_agent.CrmConnection") as MockConn, \
               patch("crm_copy_agent.EntityDependencyResolver") as MockResolver, \
               patch("crm_copy_agent.AnchorMapper") as MockMapper, \
               patch("crm_copy_agent.CopyOrchestrator") as MockOrch, \
               patch("crm_copy_agent.load_pii_file") as mock_pii:
              mock_pii.return_value = None
              mock_source = MagicMock()
              mock_target = MagicMock()
              MockConn.from_env.side_effect = [mock_source, mock_target]
              mock_resolver_instance = MagicMock()
              MockResolver.return_value = mock_resolver_instance
              mock_mapper_instance = MagicMock()
              MockMapper.return_value = mock_mapper_instance
              mock_orch_instance = MagicMock()
              MockOrch.return_value = mock_orch_instance
              main(mask_pii=False, mask_mode="star")
              MockOrch.assert_called_once()
              mock_orch_instance.run.assert_called_once()
  ```

- [ ] **Step 2: Run to verify failure**
  Run: `pytest tests/test_crm_copy_agent.py::TestMain -v`
  Expected: FAIL

- [ ] **Step 3: Implement main and load_pii_file**

  ```python
  import sys


  def load_pii_file(path: str) -> Optional[str]:
      try:
          with open(path, "r") as f:
              return f.read()
      except FileNotFoundError:
          return None


  def main(mask_pii: bool = False, mask_mode: str = "star",
           pii_file: str = "data/pii-fields.md",
           allowlist: Optional[List[str]] = None, blocklist: Optional[List[str]] = None):
      print("Connecting to source CRM...")
      source = CrmConnection.from_env("SOURCE")
      print("Connecting to target CRM...")
      target = CrmConnection.from_env("TARGET")

      print("Loading entity metadata...")
      all_entities = {}
      raw_entities = source._request("GET", "EntityDefinitions?$select=LogicalName,IsCustomEntity,SchemaName,EntitySetName")
      for ent in raw_entities.get("value", []):
          name = ent["LogicalName"]
          all_entities[name] = source.get_metadata(name)

      print("Resolving entity dependency order...")
      resolver = EntityDependencyResolver(
          all_entities,
          allowlist=allowlist or DEFAULT_ALLOWLIST,
          blocklist=blocklist or DEFAULT_BLOCKLIST,
      )
      print(f"  Forward order: {resolver.forward_order}")

      print("Resolving anchor entity mapping...")
      anchor_config = {
          "organization": {
              "pk": "organizationid",
              "source_filter": None,
              "target_filter": None,
          },
          "businessunit": {
              "pk": "businessunitid",
              "source_filter": "parentbusinessunitid eq null",
              "target_filter": "parentbusinessunitid eq null",
            },
      }
      mapper = AnchorMapper(source, target, anchor_config)

      pii_masker = None
      if mask_pii:
          print("Loading PII fields...")
          content = load_pii_file(pii_file)
          if content:
              mode = MaskMode.FAKE if mask_mode == "fake" else MaskMode.STAR
              pii_masker = PiiMasker(content, mode)
              print(f"  Loaded {len(pii_masker.fields)} PII fields, mode={mode.value}")
          else:
              print(f"  PII file not found at {pii_file}. Invoke the PII detection skill to generate it first.")
              sys.exit(1)

      orch = CopyOrchestrator(source, target, resolver, mapper, pii_masker)

      print("\n=== Truncating target ===")
      orch.truncate_target()

      print("\n=== Copying entities ===")
      orch.run()

      print("\n=== Reassigning roles ===")
      orch.reassign_roles()

      print("\nCopy complete!")


  DEFAULT_ALLOWLIST = [
      "account", "contact", "lead", "systemuser", "role", "team",
      "businessunit", "queue",
  ]
  DEFAULT_BLOCKLIST = []


  if __name__ == "__main__":
      import argparse
      parser = argparse.ArgumentParser(description="CRM Copy Agent")
      parser.add_argument("--mask-pii", action="store_true", help="Enable PII masking")
      parser.add_argument("--mask-mode", choices=["star", "fake"], default="star",
                          help="PII masking mode: star (*) or fake (synthetic values)")
      parser.add_argument("--pii-file", default="data/pii-fields.md",
                          help="Path to PII fields markdown file")
      args = parser.parse_args()
      main(mask_pii=args.mask_pii, mask_mode=args.mask_mode, pii_file=args.pii_file)
  ```

- [ ] **Step 4: Run tests to verify pass**
  Run: `pytest tests/test_crm_copy_agent.py::TestMain -v`
  Expected: all PASS

- [ ] **Step 5: Commit**
  ```bash
  git add crm_copy_agent.py tests/test_crm_copy_agent.py
  git commit -m "feat: add CLI entry point and PII file loading"
  ```

## Task 7: Agent Skill

**Files:**
- Create: `.agents/skills/crm-copy/SKILL.md`

- [ ] **Step 1: Create SKILL.md**

  ```markdown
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
  ```

- [ ] **Step 2: Commit**
  ```bash
  git add .agents/skills/crm-copy/SKILL.md
  git commit -m "feat: add CRM copy agent skill"
  ```

## Self-Review Checklist

1. **Spec coverage:** Does every section of the spec have a corresponding task?
   - PII masking prompt → Task 6 CLI + Task 7 Skill (refers user flow)
   - PII detection → Task 4 (PiiMasker) + Task 6 (load_pii_file)
   - Anchor entity mapping → Task 3 (AnchorMapper)
   - Entity dependency resolution → Task 2 (EntityDependencyResolver)
   - Truncation → Task 5 (CopyOrchestrator.truncate_target)
   - Copy with CreateMultiple → Task 5 (CopyOrchestrator.copy_entity)
   - Role reassignment → Task 5 (CopyOrchestrator.reassign_roles)
   - CLI entry point → Task 6
   - Error handling → built into copy_entity batch fallback and truncate try/except
   - Agent skill → Task 7

2. **Placeholder scan:** No TBD, TODO, "implement later", or vague steps found.

3. **Type consistency:** All method signatures and property names are consistent across tasks.

4. **No gaps:** Full flow from env vars → entity metadata → dependency order → anchor map → truncate → copy → roles is covered.
