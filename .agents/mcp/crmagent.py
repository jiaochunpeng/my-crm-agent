import os
import json
import requests
from typing import List, Dict, Any, Optional
from fastmcp import FastMCP
from msal import ConfidentialClientApplication

# --- Configuration & Auth Logic ---

# In a real scenario, use environment variables for security
TENANT_ID = "0d9d070f-a224-4c77-a434-892d3cd3577d"
CLIENT_ID = "fa2e64ae-88c9-40ae-acbc-684dfdc38689"
CLIENT_SECRET = "REPLACE_ME"
CRM_URL = "https://iscuuat.crm3.dynamics.com"

# Initialize FastMCP Server
mcp = FastMCP("CRM-Service-Manager")

def get_access_token() -> str:
    """
    Authenticates using Service Principal (Client Credentials) and returns a bearer token.
    """
    authority = f"https://login.microsoftonline.com/{TENANT_ID}"
    app = ConfidentialClientApplication(CLIENT_ID, client_credential=CLIENT_SECRET, authority=authority)
    # Scope for Dynamics 365 is the URL + /.default
    scope = [f"{CRM_URL}/.default"]
    result = app.acquire_token_for_client(scopes=scope)
    
    if "access_token" in result:
        return result["access_token"]
    else:
        raise Exception(f"Could not acquire token: {result.get('error_description')}")

def crm_request(method: str, path: str, data: Optional[Dict] = None) -> Any:
    """Helper to handle CRM Web API requests with authentication."""
    token = get_access_token()
    headers = {
        "Authorization": f"Bearer {token}",
        "OData-MaxVersion": "4.0",
        "OData-Version": "4.0",
        "Accept": "application/json",
        "Content-Type": "application/json; charset=utf-8"
    }
    url = f"{CRM_URL}/api/data/v9.2/{path}"
    response = requests.request(method, url, headers=headers, json=data)
    response.raise_for_status()
    return response.json() if response.text else None

# --- MCP Tools ---

@mcp.tool()
def list_entities(customized_entities: bool=True) -> List[Dict[str, str]]:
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
        {
            "LogicalName": e["LogicalName"],
            "DisplayName": _get_display_name(e)
        } 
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

    fk_map = {}
    for rel in data.get("ManyToOneRelationships", []):
        attr = rel.get("ReferencingAttribute")
        target = rel.get("ReferencedEntity")
        if attr and target:
            fk_map.setdefault(attr, []).append(target)

    data["resolved_fks"] = fk_map
    return data

@mcp.tool()
def query_records(entity_collection_name: str, select: Optional[str] = None, filter: Optional[str] = None, top: int = 10) -> List[Dict[str, Any]]:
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
    query_params = [f"$top={top}"]
    if select: query_params.append(f"$select={select}")
    if filter: query_params.append(f"$filter={filter}")
    
    path = f"{entity_collection_name}?" + "&".join(query_params)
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
    # CRM returns ID in the OData-EntityId header, but requests.request needs handling
    token = get_access_token()
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Prefer": "return=representation" # Returns the created object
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
    # Added $filter=IsCustomEntity eq true to the query path
    path = (
        "EntityDefinitions?$filter=IsCustomEntity eq true"
        "&$select=LogicalName,SchemaName,DisplayName,IsCustomEntity,EntitySetName"
    )
    
    try:
        data = crm_request("GET", path)
        entities = data.get("value", [])
        
        processed_metadata = []
        for e in entities:
            # Extract the label from the LocalizedLabels array
            display_name = "N/A"
            labels = e.get("DisplayName", {}).get("LocalizedLabels", [])
            if labels:
                display_name = labels[0].get("Label", "N/A")
            
            processed_metadata.append({
                "logical_name": e.get("LogicalName"),
                "schema_name": e.get("SchemaName"),
                "display_name": display_name,
                "collection_name": e.get("EntitySetName"),
                "is_custom": e.get("IsCustomEntity")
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
def get_crm_phonecalls_transcript(timestamp: str, top: int = 5000, exclude_bot: bool = True, grouped: bool = False) -> List[Dict[str, Any]]:
    """
    Retrieve phone call transcripts (Messages_file.txt annotations) from CRM created after the given timestamp.

    Args:
        timestamp (str): ISO 8601 timestamp (e.g., '2026-05-15T00:00:00Z'). Only records with
                         createdon >= this value will be returned (watermark).
        top (int): Maximum number of transcript annotations to fetch. Defaults to 5000.
        exclude_bot (bool): If True, filter out bot/copilot, IVR, and __customer__ speaker messages
                            (system notifications and DTMF entry). Defaults to True.
        grouped (bool): If True, group messages by call (annotation_id) and merge consecutive
                        messages from the same speaker. Defaults to False.

    Returns:
        List[Dict[str, Any]]:
          When grouped=False: flat list of messages, each with annotation_id, objectid, created,
                              speaker, from_user_id, text, content_type, is_control_message.
          When grouped=True: list of calls grouped by annotation_id, each with:
                              id, objectid, speaker[{speaker, transcripts[text, ...]}].
    """
    import base64
    import re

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
                    "is_control_message": msg.get("isControlMessage")
                })
    return messages


if __name__ == "__main__":
    mcp.run()