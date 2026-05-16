import os
import re
import sys
import time
import enum
import json
import uuid
import base64
import requests
from typing import List, Dict, Any, Optional, Tuple
from msal import ConfidentialClientApplication
from faker import Faker
from fastmcp import FastMCP

mcp = FastMCP("CRM-Agent")

TENANT_ID = "0d9d070f-a224-4c77-a434-892d3cd3577d"
CLIENT_ID = "fa2e64ae-88c9-40ae-acbc-684dfdc38689"
CLIENT_SECRET = "REPLACE_ME"
CRM_URL = "https://iscuuat.crm3.dynamics.com"

SYSTEMUSER_LOGIN_FIELDS = {"internalemailaddress", "domainname"}
DEFAULT_ALLOWLIST = ["account", "contact", "lead", "systemuser", "role", "team", "businessunit", "queue"]
DEFAULT_BLOCKLIST = []


def get_access_token() -> str:
    authority = f"https://login.microsoftonline.com/{TENANT_ID}"
    app = ConfidentialClientApplication(CLIENT_ID, client_credential=CLIENT_SECRET, authority=authority)
    scope = [f"{CRM_URL}/.default"]
    result = app.acquire_token_for_client(scopes=scope)
    if "access_token" in result:
        return result["access_token"]
    raise Exception(f"Could not acquire token: {result.get('error_description')}")


def crm_request(method: str, path: str, data: Optional[Dict] = None) -> Any:
    token = get_access_token()
    headers = {
        "Authorization": f"Bearer {token}",
        "OData-MaxVersion": "4.0",
        "OData-Version": "4.0",
        "Accept": "application/json",
        "Content-Type": "application/json; charset=utf-8",
    }
    url = f"{CRM_URL}/api/data/v9.2/{path}"
    response = requests.request(method, url, headers=headers, json=data)
    response.raise_for_status()
    return response.json() if response.text else None


class AuthError(Exception):
    pass


class CrmConnection:
    def __init__(self, tenant_id: str, client_id: str, client_secret: str, crm_url: str):
        self.tenant_id = tenant_id
        self.client_id = client_id
        self.client_secret = client_secret
        self.crm_url = crm_url.rstrip("/")
        self._token: Optional[str] = None

    @classmethod
    def from_env(cls, prefix: str = "CRM") -> "CrmConnection":
        url_env = "CRM_URL" if prefix in ("", "CRM") else f"{prefix}_CRM_URL"
        tenant = os.environ.get(f"{prefix}_TENANT_ID")
        client = os.environ.get(f"{prefix}_CLIENT_ID")
        secret = os.environ.get(f"{prefix}_CLIENT_SECRET")
        url = os.environ.get(url_env)
        if all([tenant, client, secret, url]):
            return cls(tenant, client, secret, url)
        missing = [f"{prefix}_TENANT_ID", f"{prefix}_CLIENT_ID", f"{prefix}_CLIENT_SECRET", url_env]
        missing = [k for k in missing if not os.environ.get(k)]
        raise ValueError(f"Missing env vars: {missing}")

    @classmethod
    def from_hardcoded(cls) -> "CrmConnection":
        return cls(TENANT_ID, CLIENT_ID, CLIENT_SECRET, CRM_URL)

    @classmethod
    def from_env_or_hardcoded(cls) -> "CrmConnection":
        try:
            return cls.from_env()
        except ValueError:
            return cls.from_hardcoded()

    def _get_token(self) -> str:
        if self._token:
            return self._token
        authority = f"https://login.microsoftonline.com/{self.tenant_id}"
        app = ConfidentialClientApplication(
            self.tenant_id, client_credential=self.client_secret, authority=authority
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

    def request(self, method: str, path: str, data: Optional[Dict] = None,
                headers: Optional[Dict] = None) -> Any:
        url = f"{self.crm_url}/api/data/v9.2/{path}"
        h = headers or self._headers()
        resp = requests.request(method, url, headers=h, json=data)
        resp.raise_for_status()
        return resp.json() if resp.text else None

    def get_metadata(self, entity_name: str) -> Dict[str, Any]:
        path = (
            f"EntityDefinitions(LogicalName='{entity_name}')"
            f"?$expand=Attributes($select=LogicalName,AttributeType),"
            f"ManyToOneRelationships($select=ReferencingAttribute,ReferencedEntity)"
        )
        data = self.request("GET", path)
        return _resolve_fk_relationships(data)

    def get_entity_set_name(self, entity_logical_name: str) -> str:
        path = f"EntityDefinitions(LogicalName='{entity_logical_name}')?$select=EntitySetName"
        data = self.request("GET", path)
        return data.get("EntitySetName", entity_logical_name + "s")

    def get_schema_name(self, entity_logical_name: str) -> str:
        path = f"EntityDefinitions(LogicalName='{entity_logical_name}')?$select=SchemaName"
        data = self.request("GET", path)
        return data.get("SchemaName", entity_logical_name)

    def get_primary_key(self, entity_logical_name: str) -> str:
        metadata = self.get_metadata(entity_logical_name)
        for attr in metadata.get("Attributes", []):
            if attr.get("AttributeType") == "PrimaryId":
                return attr["LogicalName"]
        return entity_logical_name + "id"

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
            result = self.request("GET", path)
            batch = result.get("value", [])
            records.extend(batch)
            if len(batch) < top:
                break
            skip += top
        return records

    def create_multiple(self, entity_set: str, schema_name: str,
                        targets: List[Dict[str, Any]]) -> Dict[str, Any]:
        path = f"{entity_set}/Microsoft.Dynamics.CRM.CreateMultiple"
        payload = []
        for t in targets:
            rec = dict(t)
            rec["@odata.type"] = f"Microsoft.Dynamics.CRM.{schema_name}"
            payload.append(rec)
        return self.request("POST", path, data={"Targets": payload})

    def submit_bulk_delete(self, entity_logical_name: str) -> Dict[str, Any]:
        query = {
            "QuerySet": [{
                "@odata.type": "#Microsoft.Dynamics.CRM.QueryExpression",
                "EntityName": entity_logical_name,
                "ColumnSet": {"AllColumns": False, "Columns": []},
                "Criteria": {"FilterOperator": 0, "Conditions": []},
                "Distinct": False,
                "IsQuickFindFilter": False,
                "PageInfo": {"ReturnTotalRecordCountOnly": False, "Count": 0, "PageNumber": 0},
            }],
            "JobName": f"Truncate {entity_logical_name} via copy agent",
            "SendEmailNotification": False,
            "RunNow": True,
        }
        return self.request("POST", "BulkDelete", data=query)

    def poll_bulk_delete(self, job_id: str, timeout_sec: int = 300) -> Dict[str, Any]:
        start = time.time()
        while True:
            result = self.request("GET", f"asyncoperations({job_id})")
            status = result.get("statuscode")
            if status == 30:
                return result
            if status in (31, 32):
                raise Exception(f"BulkDelete job failed: {result.get('message')}")
            if time.time() - start > timeout_sec:
                raise TimeoutError("BulkDelete job timed out")
            time.sleep(10)

    @staticmethod
    def _parse_batch_response(response_text: str) -> List[Dict[str, Any]]:
        results = []
        boundary = None
        for line in response_text.splitlines():
            if line.startswith("--batchresponse_"):
                boundary = line[2:]
                break
        if not boundary:
            return results
        parts = response_text.split("--" + boundary)
        for part in parts:
            if "changesetresponse" not in part:
                continue
            cr_parts = part.split("--changesetresponse_")
            for cr_part in cr_parts[1:]:
                status_line = None
                body_lines = []
                in_body = False
                for line in cr_part.splitlines():
                    if line.startswith("HTTP/1.1"):
                        status_line = line
                        in_body = True
                        continue
                    if line.startswith("--"):
                        break
                    if in_body and line.strip():
                        body_lines.append(line)
                if status_line:
                    status_code = int(status_line.split(" ")[1])
                    body_text = "".join(body_lines) if body_lines else "{}"
                    try:
                        body = json.loads(body_text)
                    except json.JSONDecodeError:
                        body = {"raw": body_text}
                    results.append({"status_code": status_code, "body": body})
        return results

    def batch_update(self, entity_set: str,
                     updates: List[Tuple[str, Dict[str, Any]]]) -> List[Dict[str, Any]]:
        if not updates:
            return []
        token = self._get_token()
        batch_guid = str(uuid.uuid4())
        changeset_guid = str(uuid.uuid4())
        lines = [
            f"--batch_{batch_guid}",
            f"Content-Type: multipart/mixed; boundary=changeset_{changeset_guid}",
            "",
        ]
        for idx, (record_id, update_data) in enumerate(updates):
            body = json.dumps(update_data, separators=(",", ":"))
            lines.extend([
                f"--changeset_{changeset_guid}",
                "Content-Type: application/http",
                "Content-Transfer-Encoding: binary",
                f"Content-ID: {idx + 1}",
                "",
                f"PATCH {entity_set}({record_id}) HTTP/1.1",
                "Content-Type: application/json",
                "",
                body,
                "",
            ])
        lines.extend([f"--changeset_{changeset_guid}--", f"--batch_{batch_guid}--"])
        body = "\r\n".join(lines)
        url = f"{self.crm_url}/api/data/v9.2/$batch"
        headers = {
            "Authorization": f"Bearer {token}",
            "OData-MaxVersion": "4.0",
            "OData-Version": "4.0",
            "Accept": "application/json",
            "Content-Type": f"multipart/mixed; boundary=batch_{batch_guid}",
        }
        resp = requests.post(url, headers=headers, data=body)
        resp.raise_for_status()
        return self._parse_batch_response(resp.text)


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
            if len(value) >= 7:
                return value[:3] + "*" * (len(value) - 3)
            return value[:2] + "*" * (len(value) - 2)
        if len(value) <= 2:
            return value + "***"
        if value[0].isdigit():
            return value[:3] + "***"
        return value[0] + "***"

    def _mask_fake(self, value: str) -> str:
        if not value:
            return value
        if self.EMAIL_PATTERN.match(value):
            return self._fake.email()
        if value.isdigit() and len(value) >= 7:
            return self._fake.phone_number()
        seed = abs(hash(value)) % (2**31)
        Faker.seed(seed)
        return Faker().first_name()

    def mask(self, value: str) -> str:
        if self.mode == MaskMode.FAKE:
            return self._mask_fake(value)
        return self._mask_star(value)

    def apply(self, entity_name: str, record: Dict[str, Any]) -> Dict[str, Any]:
        result = {}
        for field_name, value in record.items():
            if value and (entity_name, field_name) in self.fields:
                if entity_name == "systemuser" and field_name in SYSTEMUSER_LOGIN_FIELDS:
                    result[field_name] = value
                else:
                    result[field_name] = self.mask(str(value))
            else:
                result[field_name] = value
        return result

    def fields_for_entity(self, entity_name: str) -> List[str]:
        return [f for (e, f) in self.fields if e == entity_name]

    def entities(self) -> List[str]:
        seen = set()
        result = []
        for e, f in sorted(self.fields):
            if e not in seen:
                seen.add(e)
                result.append(e)
        return result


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
        if self._allowlist and name not in self._allowlist:
            return False
        return True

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
                            self.target.request("POST", entity_set, data=rec)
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
            entity_set = self.source.get_entity_set_name("systemuser")
            users = self.source.query_all(entity_set, select="systemuserid")
            for user in users:
                src_user_id = user["systemuserid"]
                roles_path = f"systemusers({src_user_id})/systemuserroles_association"
                assigned = self.source.request("GET", roles_path)
                role_ids = [r["roleid"] for r in assigned.get("value", []) if "roleid" in r]
                if not role_ids:
                    continue
                target_user_id = self.mapper.lookup(src_user_id) or src_user_id
                for role_id in role_ids:
                    mapped_role = self.mapper.lookup(role_id) or role_id
                    target_path = f"systemusers({target_user_id})/systemuserroles_association/$ref"
                    body = {
                        "@odata.id": f"{self.target.crm_url}/api/data/v9.2/roles({mapped_role})"
                    }
                    try:
                        self.target.request("POST", target_path, data=body)
                    except Exception as e:
                        print(f"    Failed role assign user={src_user_id} role={role_id}: {e}")
            print("  Role reassignment done.")
        except Exception as e:
            print(f"  Role reassignment failed: {e}")


def load_pii_file(path: str) -> Optional[str]:
    try:
        with open(path, "r") as f:
            return f.read()
    except FileNotFoundError:
        return None


def _build_orchestrator(
    mask_pii: bool = False,
    mask_mode: str = "star",
    pii_file: Optional[str] = "data/pii-fields.md",
    allowlist: Optional[List[str]] = None,
    blocklist: Optional[List[str]] = None,
) -> CopyOrchestrator:
    source = CrmConnection.from_env("SOURCE")
    target = CrmConnection.from_env("TARGET")
    raw_entities = source.request(
        "GET",
        "EntityDefinitions?$select=LogicalName,IsCustomEntity,SchemaName,EntitySetName",
    )
    all_entities = {}
    for ent in raw_entities.get("value", []):
        name = ent["LogicalName"]
        all_entities[name] = source.get_metadata(name)
    resolver = EntityDependencyResolver(
        all_entities,
        allowlist=allowlist or DEFAULT_ALLOWLIST,
        blocklist=blocklist or DEFAULT_BLOCKLIST,
    )
    anchor_config = {
        "organization": {"pk": "organizationid", "source_filter": None, "target_filter": None},
        "businessunit": {
            "pk": "businessunitid",
            "source_filter": "parentbusinessunitid eq null",
            "target_filter": "parentbusinessunitid eq null",
        },
    }
    mapper = AnchorMapper(source, target, anchor_config)
    pii_masker = None
    if mask_pii:
        content = load_pii_file(pii_file) if pii_file else None
        if content:
            mode = MaskMode.FAKE if mask_mode == "fake" else MaskMode.STAR
            pii_masker = PiiMasker(content, mode)
        else:
            raise FileNotFoundError(
                f"PII file not found at {pii_file}. Invoke the PII detection skill to generate it first."
            )
    return CopyOrchestrator(source, target, resolver, mapper, pii_masker)


def _resolve_fk_relationships(data: Dict[str, Any]) -> Dict[str, Any]:
    fk_map = {}
    for rel in data.get("ManyToOneRelationships", []):
        attr = rel.get("ReferencingAttribute")
        target = rel.get("ReferencedEntity")
        if attr and target:
            fk_map.setdefault(attr, []).append(target)
    data["resolved_fks"] = fk_map
    return data


# =============================================================================
# MCP Tools
# =============================================================================


@mcp.tool()
def list_entities(customized_entities: bool = True) -> List[Dict[str, str]]:
    """
    List all available entities (tables) in the CRM system.

    Returns:
        List[Dict[str, str]]: A list of dictionaries containing 'LogicalName' and 'DisplayName'.
    """
    path = "EntityDefinitions?$select=LogicalName,DisplayName"
    data = crm_request("GET", path)

    def _get_display_name(e):
        display_name = e.get("DisplayName")
        if not display_name:
            return "N/A"
        labels = display_name.get("LocalizedLabels", [])
        return labels[0].get("Label", "N/A") if labels else "N/A"

    return [
        {"LogicalName": e["LogicalName"], "DisplayName": _get_display_name(e)}
        for e in data.get("value", [])
    ]


@mcp.tool()
def get_entity_metadata(entity_name: str) -> Dict[str, Any]:
    """
    Retrieve full metadata for a specific entity, including attributes/fields.
    Also resolves FK names for all lookup-type attributes.

    Args:
        entity_name (str): The logical name of the entity (e.g., 'account', 'contact').

    Returns:
        Dict[str, Any]: Metadata details including Attributes, ManyToOneRelationships (FKs),
                        and resolved_fks (attribute → referenced entity lookup map).
    """
    path = (
        f"EntityDefinitions(LogicalName='{entity_name}')"
        f"?$expand=Attributes($select=LogicalName,DisplayName,AttributeType),"
        f"ManyToOneRelationships($select=ReferencingAttribute,ReferencedEntity)"
    )
    data = crm_request("GET", path)
    return _resolve_fk_relationships(data)


@mcp.tool()
def query_records(entity_collection_name: str, select: Optional[str] = None,
                  filter: Optional[str] = None, top: int = 10) -> List[Dict[str, Any]]:
    """
    Execute a GET query against a CRM entity collection using OData syntax.

    Args:
        entity_collection_name (str): The plural logical name (e.g., 'accounts', 'contacts').
        select (str, optional): Comma-separated list of fields to return.
        filter (str, optional): OData filter string (e.g., "statecode eq 0").
        top (int): Maximum number of records to return. Defaults to 10.

    Returns:
        List[Dict[str, Any]]: List of record dictionaries.
    """
    params = [f"$top={top}"]
    if select:
        params.append(f"$select={select}")
    if filter:
        params.append(f"$filter={filter}")
    path = f"{entity_collection_name}?" + "&".join(params)
    result = crm_request("GET", path)
    return result.get("value", [])


@mcp.tool()
def create_record(entity_collection_name: str, record_data: Dict[str, Any]) -> str:
    """
    Create a new record in the CRM.

    Args:
        entity_collection_name (str): Plural name of the entity (e.g., 'accounts').
        record_data (Dict[str, Any]): Dictionary of field names and values.

    Returns:
        str: Success message or the ID of the created record.
    """
    token = get_access_token()
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Prefer": "return=representation",
    }
    url = f"{CRM_URL}/api/data/v9.2/{entity_collection_name}"
    response = requests.post(url, headers=headers, json=record_data)
    response.raise_for_status()
    return f"Successfully created record. ID: {response.json().get('accountid', 'Created')}"


@mcp.tool()
def update_record(entity_collection_name: str, record_id: str, update_data: Dict[str, Any]) -> str:
    """
    Update an existing record by ID.

    Args:
        entity_collection_name (str): Plural name of the entity.
        record_id (str): The GUID of the record to update.
        update_data (Dict[str, Any]): Fields to update.

    Returns:
        str: Status message.
    """
    path = f"{entity_collection_name}({record_id})"
    crm_request("PATCH", path, data=update_data)
    return f"Record {record_id} updated successfully."


@mcp.tool()
def get_custom_entities_metadata() -> str:
    """
    Retrieves high-level metadata specifically for all CUSTOM entities (tables) in the CRM.
    This excludes standard out-of-the-box system entities.

    Returns:
        str: A JSON formatted string containing an array of custom entity metadata.
    """
    path = (
        "EntityDefinitions?$filter=IsCustomEntity eq true"
        "&$select=LogicalName,SchemaName,DisplayName,IsCustomEntity,EntitySetName"
    )
    try:
        data = crm_request("GET", path)
        entities = data.get("value", [])
        processed_metadata = []
        for e in entities:
            display_name = "N/A"
            labels = e.get("DisplayName", {}).get("LocalizedLabels", [])
            if labels:
                display_name = labels[0].get("Label", "N/A")
            processed_metadata.append({
                "logical_name": e.get("LogicalName"),
                "schema_name": e.get("SchemaName"),
                "display_name": display_name,
                "collection_name": e.get("EntitySetName"),
                "is_custom": e.get("IsCustomEntity"),
            })
        return json.dumps(processed_metadata, indent=2)
    except Exception as e:
        return json.dumps({"error": f"Failed to retrieve custom metadata: {str(e)}"})


@mcp.tool()
def get_crm_notes(timestamp: str, top: int = 5000) -> List[Dict[str, Any]]:
    """
    Retrieve notes (annotations) from CRM created or modified after the given timestamp.

    Args:
        timestamp (str): ISO 8601 timestamp (e.g., '2026-05-15T00:00:00Z'). Only records with
                         modifiedon >= this value will be returned.
        top (int): Maximum number of records to return. Defaults to 5000.

    Returns:
        List[Dict[str, Any]]: List of annotation records with fields: annotationid, subject,
                              notetext, createdon, modifiedon, _objectid_value, objecttypecode.
    """
    filter_str = f"modifiedon ge {timestamp}"
    select_str = "annotationid,subject,notetext,createdon,modifiedon,_objectid_value,objecttypecode"
    path = f"annotations?$select={select_str}&$filter={filter_str}&$top={top}"
    result = crm_request("GET", path)
    return result.get("value", [])


@mcp.tool()
def get_crm_emails(timestamp: str, top: int = 5000) -> List[Dict[str, Any]]:
    """
    Retrieve emails from CRM created or modified after the given timestamp.

    Args:
        timestamp (str): ISO 8601 timestamp (e.g., '2026-05-15T00:00:00Z'). Only records with
                         modifiedon >= this value will be returned.
        top (int): Maximum number of records to return. Defaults to 5000.

    Returns:
        List[Dict[str, Any]]: List of email records with fields: activityid, subject,
                              description, sender, torecipients, createdon, modifiedon.
    """
    filter_str = f"modifiedon ge {timestamp}"
    select_str = "activityid,subject,description,sender,torecipients,createdon,modifiedon"
    path = f"emails?$select={select_str}&$filter={filter_str}&$top={top}"
    result = crm_request("GET", path)
    return result.get("value", [])


@mcp.tool()
def get_crm_phonecalls(timestamp: str, top: int = 5000) -> List[Dict[str, Any]]:
    """
    Retrieve phone calls from CRM created or modified after the given timestamp.

    Args:
        timestamp (str): ISO 8601 timestamp (e.g., '2026-05-15T00:00:00Z'). Only records with
                         modifiedon >= this value will be returned.
        top (int): Maximum number of records to return. Defaults to 5000.

    Returns:
        List[Dict[str, Any]]: List of phonecall records with fields: activityid, subject,
                              description, directioncode, owninguser (resolved),
                              _ownerid_value, _regardingobjectid_value, createdon, modifiedon.
    """
    filter_str = f"modifiedon ge {timestamp}"
    select_str = "activityid,subject,description,directioncode,_ownerid_value,_regardingobjectid_value,createdon,modifiedon"
    path = f"phonecalls?$select={select_str}&$expand=owninguser($select=fullname)&$filter={filter_str}&$top={top}"
    result = crm_request("GET", path)
    return result.get("value", [])


@mcp.tool()
def get_crm_phonecalls_transcript(timestamp: str, top: int = 5000, exclude_bot: bool = True,
                                  grouped: bool = False) -> List[Dict[str, Any]]:
    """
    Retrieve phone call transcripts (Messages_file.txt annotations) from CRM created after the given timestamp.

    Args:
        timestamp (str): ISO 8601 timestamp (e.g., '2026-05-15T00:00:00Z'). Only records with
                         createdon >= this value will be returned (watermark).
        top (int): Maximum number of transcript annotations to fetch. Defaults to 5000.
        exclude_bot (bool): If True, filter out bot/copilot, IVR, and __customer__ speaker messages.
                            Defaults to True.
        grouped (bool): If True, group messages by call (annotation_id) and merge consecutive
                        messages from the same speaker. Defaults to False.

    Returns:
        List[Dict[str, Any]]:
          When grouped=False: flat list of messages, each with annotation_id, objectid, created,
                              speaker, from_user_id, text, content_type, is_control_message.
          When grouped=True: list of calls grouped by annotation_id, each with:
                              id, objectid, speaker[{speaker, transcripts[text, ...]}].
    """
    filter_str = f"filename eq 'Messages_file.txt' and createdon ge {timestamp}"
    select_str = "annotationid,documentbody,_objectid_value,createdon,filename"
    path = f"annotations?$select={select_str}&$filter={filter_str}&$orderby=createdon asc&$top={top}"
    result = crm_request("GET", path)
    annotations = result.get("value", [])

    _bot_speaker_pattern = re.compile(r"(bot|copilot)", re.IGNORECASE)

    def _customer_related_speaker(speaker):
        return speaker and speaker.lower() in ("__customer__", "ivr")

    def _is_excluded(msg):
        if msg.get("isControlMessage"):
            return True
        if not exclude_bot:
            return False
        speaker = msg.get("from", {}).get("application", {}).get("displayName")
        if _customer_related_speaker(speaker):
            return True
        if speaker and _bot_speaker_pattern.search(speaker):
            return True
        return False

    if grouped:
        calls = []
        for ann in annotations:
            annotation_id = ann["annotationid"]
            objectid = ann.get("_objectid_value")
            if not ann.get("documentbody"):
                continue
            try:
                file_bytes = base64.b64decode(ann["documentbody"])
                text_content = file_bytes.decode("utf-8")
            except Exception:
                continue
            outer = json.loads(text_content)
            speakers = []
            last_speaker = None
            for item in outer:
                content_str = item.get("Content")
                if not content_str:
                    continue
                inner_messages = json.loads(content_str)
                for msg in inner_messages:
                    if _is_excluded(msg):
                        continue
                    speaker = msg.get("from", {}).get("application", {}).get("displayName")
                    text = msg.get("content")
                    if speaker == last_speaker:
                        speakers[-1]["transcripts"].append(text)
                    else:
                        speakers.append({"speaker": speaker, "transcripts": [text]})
                        last_speaker = speaker
            if speakers:
                calls.append({"id": annotation_id, "objectid": objectid, "speaker": speakers})
        return calls

    messages = []
    for ann in annotations:
        annotation_id = ann["annotationid"]
        objectid = ann.get("_objectid_value")
        if not ann.get("documentbody"):
            continue
        try:
            file_bytes = base64.b64decode(ann["documentbody"])
            text_content = file_bytes.decode("utf-8")
        except Exception:
            continue
        outer = json.loads(text_content)
        for item in outer:
            content_str = item.get("Content")
            if not content_str:
                continue
            inner_messages = json.loads(content_str)
            for msg in inner_messages:
                if _is_excluded(msg):
                    continue
                speaker = msg.get("from", {}).get("application", {}).get("displayName")
                text = msg.get("content")
                messages.append({
                    "annotation_id": annotation_id,
                    "objectid": objectid,
                    "created": msg.get("created"),
                    "speaker": speaker,
                    "from_user_id": msg.get("fromUserId"),
                    "text": text,
                    "content_type": msg.get("contentType"),
                    "is_control_message": msg.get("isControlMessage"),
                })
    return messages


@mcp.tool()
def mask_pii_entity(
    entity_name: str,
    mode: str = "star",
    dry_run: bool = False,
    batch_size: int = 100,
    pii_file: str = "data/pii-fields.md",
) -> str:
    """
    Mask PII fields for all records of a specific entity using batch updates.

    Connects to CRM via CRM_* env vars (falls back to hardcoded values).
    The systemuser entity's internalemailaddress and domainname fields are always
    preserved (never masked) to protect login credentials.

    Args:
        entity_name: Logical name of the entity (e.g., 'contact', 'account').
        mode: 'star' for *** masking or 'fake' for synthetic data replacement.
        dry_run: If True, only preview changes without applying them.
        batch_size: Number of records per batch update (max 1000, default 100).
        pii_file: Path to PII fields markdown file (relative to working directory).

    Returns:
        Summary of masked records, fields, and any errors.
    """
    conn = CrmConnection.from_env_or_hardcoded()
    content = load_pii_file(pii_file)
    if not content:
        return f"PII file not found at {pii_file}. Run the pii-detector-crm skill first."

    mask_mode = MaskMode.FAKE if mode == "fake" else MaskMode.STAR
    masker = PiiMasker(content, mask_mode)

    fields_to_mask = masker.fields_for_entity(entity_name)
    if not fields_to_mask:
        return f"No PII fields configured for entity '{entity_name}' in {pii_file}."

    entity_set = conn.get_entity_set_name(entity_name)
    pk_field = conn.get_primary_key(entity_name)

    select_fields = [pk_field] + fields_to_mask
    records = conn.query_all(entity_set, select=",".join(select_fields))
    if not records:
        return f"No records found for entity '{entity_name}'."

    masked_count = 0
    skipped_count = 0
    errors = []
    preview_lines = []

    for i in range(0, len(records), batch_size):
        batch = records[i:i + batch_size]
        updates = []
        for record in batch:
            record_id = record.get(pk_field)
            if not record_id:
                continue
            masked = masker.apply(entity_name, dict(record))
            changes = {}
            for field in fields_to_mask:
                original = record.get(field)
                new_val = masked.get(field)
                entity_preserve = entity_name == "systemuser" and field in SYSTEMUSER_LOGIN_FIELDS
                if entity_preserve:
                    if original is not None:
                        skipped_count += 1
                        if dry_run:
                            preview_lines.append(
                                f"  {field}: '{original}' -> (preserved - login field)")
                    continue
                if new_val != original:
                    changes[field] = new_val
                    if dry_run:
                        preview_lines.append(f"  {field}: '{original}' -> '{new_val}'")
            if changes:
                updates.append((record_id, changes))
                masked_count += 1

        if dry_run:
            continue
        if not updates:
            continue

        try:
            results = conn.batch_update(entity_set, updates)
            for r in results:
                if r["status_code"] >= 400:
                    errors.append(f"HTTP {r['status_code']}: {r['body']}")
        except Exception as e:
            errors.append(f"Batch failed for records {i}-{i + len(batch)}: {str(e)}")

    status = "DRY RUN" if dry_run else "COMPLETED"
    summary = [
        f"Entity: {entity_name}",
        f"Status: {status}",
        f"Total records: {len(records)}",
        f"Fields masked: {fields_to_mask}",
        f"Records with changes: {masked_count}",
    ]
    if skipped_count:
        summary.append(f"Login fields preserved (skipped): {skipped_count}")
    if dry_run and preview_lines:
        summary.append("")
        summary.append("Preview of changes:")
        summary.extend(preview_lines)
    if errors:
        summary.append("")
        summary.append(f"Errors ({len(errors)}):")
        summary.extend(errors[:10])
        if len(errors) > 10:
            summary.append(f"  ... and {len(errors) - 10} more errors")
    return "\n".join(summary)


@mcp.tool()
def mask_pii_all(
    mode: str = "star",
    dry_run: bool = False,
    batch_size: int = 100,
    pii_file: str = "data/pii-fields.md",
) -> str:
    """
    Mask PII fields across all entities listed in the PII file using batch updates.

    Connects to CRM via CRM_* env vars (falls back to hardcoded values).
    The systemuser entity's internalemailaddress and domainname fields are always
    preserved (never masked) to protect login credentials.

    Args:
        mode: 'star' for *** masking or 'fake' for synthetic data replacement.
        dry_run: If True, only preview changes without applying them.
        batch_size: Number of records per batch update (max 1000, default 100).
        pii_file: Path to PII fields markdown file (relative to working directory).

    Returns:
        Per-entity summary of masked records, fields, and any errors.
    """
    content = load_pii_file(pii_file)
    if not content:
        return f"PII file not found at {pii_file}. Run the pii-detector-crm skill first."
    entities = PiiMasker(content).entities()
    if not entities:
        return f"No entities found in {pii_file}."
    results = []
    for entity_name in entities:
        result = mask_pii_entity(
            entity_name=entity_name, mode=mode, dry_run=dry_run,
            batch_size=batch_size, pii_file=pii_file,
        )
        results.append(result)
        results.append("")
    return "\n".join(results)


@mcp.tool()
def run_crm_copy(
    mask_pii: bool = False,
    mask_mode: str = "star",
    pii_file: str = "data/pii-fields.md",
    allowlist: Optional[List[str]] = None,
    blocklist: Optional[List[str]] = None,
) -> str:
    """
    Copy all configured entities from source to target CRM environment.

    Connects to source/target via SOURCE_* / TARGET_* env vars,
    resolves entity dependency order, truncates target entities,
    copies data with optional PII masking, and reassigns role-to-user associations.

    Args:
        mask_pii: Enable PII masking using the configured pii_file.
        mask_mode: 'star' for *** masking or 'fake' for synthetic data replacement.
        pii_file: Path to PII fields markdown file (relative to working directory).
        allowlist: Entity logical names to copy (defaults to standard entities).
        blocklist: Entity logical names to exclude from copy.
    """
    orch = _build_orchestrator(mask_pii, mask_mode, pii_file, allowlist, blocklist)
    orch.truncate_target()
    orch.run()
    orch.reassign_roles()
    return "CRM copy completed successfully."


@mcp.tool()
def truncate_target(
    allowlist: Optional[List[str]] = None,
    blocklist: Optional[List[str]] = None,
) -> str:
    """
    Truncate (bulk delete) all non-anchor entities in the target CRM environment.

    Uses SOURCE_* / TARGET_* env vars for connection configuration.
    Preserves anchor entities (organization, root business unit) from deletion.

    Args:
        allowlist: Entity logical names to include (defaults to standard entities).
        blocklist: Entity logical names to exclude.
    """
    orch = _build_orchestrator(False, "star", None, allowlist, blocklist)
    orch.truncate_target()
    return "Target truncation completed."


if __name__ == "__main__":
    mcp.run()
