import os
import re
import time
import enum
import requests
from typing import List, Dict, Any, Optional
from msal import ConfidentialClientApplication
from faker import Faker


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
        payload = []
        for t in targets:
            rec = dict(t)
            rec["@odata.type"] = f"Microsoft.Dynamics.CRM.{schema_name}"
            payload.append(rec)
        return self._request("POST", path, data={"Targets": payload})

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
        metadata = self.get_metadata(entity_logical_name)
        for attr in metadata.get("Attributes", []):
            if attr.get("AttributeType") == "PrimaryId":
                return attr["LogicalName"]
        return entity_logical_name + "id"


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
        for field_name, value in record.items():
            if value and (entity_name, field_name) in self.fields:
                record[field_name] = self.mask(str(value))
        return record
