import json
import base64
import pytest
from tests.conftest import MockResponse, make_crm_response

# Import all tool functions directly
from crmagent import (
    list_entities,
    get_entity_metadata,
    query_records,
    create_record,
    update_record,
    get_custom_entities_metadata,
    get_crm_notes,
    get_crm_emails,
    get_crm_phonecalls,
    get_crm_phonecalls_transcript,
)


# =============================================================================
# list_entities
# =============================================================================

class TestListEntities:
    def test_returns_entities(self, mock_requests_request):
        mock_requests_request.return_value = MockResponse(make_crm_response([
            {"LogicalName": "account", "DisplayName": {"LocalizedLabels": [{"Label": "Account"}]}},
            {"LogicalName": "contact", "DisplayName": {"LocalizedLabels": [{"Label": "Contact"}]}},
        ]))
        result = list_entities()
        assert len(result) == 2
        assert result[0] == {"LogicalName": "account", "DisplayName": "Account"}
        assert result[1] == {"LogicalName": "contact", "DisplayName": "Contact"}

    def test_empty_result(self, mock_requests_request):
        mock_requests_request.return_value = MockResponse(make_crm_response([]))
        assert list_entities() == []

    def test_falls_back_to_n_a_when_no_label(self, mock_requests_request):
        mock_requests_request.return_value = MockResponse(make_crm_response([
            {"LogicalName": "foo", "DisplayName": {}},
        ]))
        result = list_entities()
        assert result[0]["DisplayName"] == "N/A"

    def test_handles_null_display_name(self, mock_requests_request):
        mock_requests_request.return_value = MockResponse(make_crm_response([
            {"LogicalName": "bar", "DisplayName": None},
        ]))
        result = list_entities()
        assert result[0]["DisplayName"] == "N/A"


# =============================================================================
# get_entity_metadata
# =============================================================================

class TestGetEntityMetadata:
    def test_returns_metadata(self, mock_requests_request):
        fake_metadata = {
            "LogicalName": "account",
            "Attributes": [],
            "ManyToOneRelationships": [
                {"ReferencingAttribute": "ownerid", "ReferencedEntity": "systemuser"},
            ],
        }
        mock_requests_request.return_value = MockResponse(fake_metadata)
        result = get_entity_metadata("account")
        assert result["LogicalName"] == "account"
        assert result["resolved_fks"] == {"ownerid": ["systemuser"]}

    def test_passes_entity_name(self, mock_requests_request):
        mock_requests_request.return_value = MockResponse({
            "ManyToOneRelationships": [],
        })
        get_entity_metadata("contact")
        call_path = mock_requests_request.call_args[0][1]
        assert "LogicalName='contact'" in call_path


# =============================================================================
# query_records
# =============================================================================

class TestQueryRecords:
    def test_basic_query(self, mock_requests_request):
        mock_requests_request.return_value = MockResponse(make_crm_response([
            {"accountid": "1", "name": "Acme"},
        ]))
        result = query_records("accounts", top=5)
        assert len(result) == 1
        assert result[0]["name"] == "Acme"

    def test_with_select_filter(self, mock_requests_request):
        mock_requests_request.return_value = MockResponse(make_crm_response([]))
        query_records("contacts", select="fullname,email", filter="statecode eq 0", top=100)
        url = mock_requests_request.call_args[0][1]
        assert "$select=fullname,email" in url
        assert "$filter=statecode eq 0" in url
        assert "$top=100" in url


# =============================================================================
# create_record
# =============================================================================

class TestCreateRecord:
    def test_creates_and_returns_success(self, mock_requests_post):
        mock_requests_post.return_value = MockResponse({"accountid": "new-guid-123"})
        msg = create_record("accounts", {"name": "New Co"})
        assert "Successfully created record" in msg
        assert "new-guid-123" in msg

    def test_sends_correct_headers(self, mock_requests_post):
        mock_requests_post.return_value = MockResponse({"accountid": "x"})
        create_record("accounts", {"name": "Test"})
        headers = mock_requests_post.call_args[1]["headers"]
        assert headers["Authorization"] == "Bearer fake-access-token-12345"
        assert headers["Prefer"] == "return=representation"
        assert mock_requests_post.call_args[1]["json"] == {"name": "Test"}


# =============================================================================
# update_record
# =============================================================================

class TestUpdateRecord:
    def test_returns_success(self, mock_requests_request):
        mock_requests_request.return_value = MockResponse(None, 204)
        msg = update_record("accounts", "guid-1", {"name": "Updated"})
        assert "guid-1 updated successfully" in msg

    def test_patches_correct_url(self, mock_requests_request):
        mock_requests_request.return_value = MockResponse(None, 204)
        update_record("contacts", "abc-123", {"telephone": "555"})
        args = mock_requests_request.call_args
        assert args[0][0] == "PATCH"
        assert "contacts(abc-123)" in args[0][1]
        assert args[1]["json"] == {"telephone": "555"}


# =============================================================================
# get_custom_entities_metadata
# =============================================================================

class TestGetCustomEntitiesMetadata:
    def test_returns_custom_entities(self, mock_requests_request):
        mock_requests_request.return_value = MockResponse(make_crm_response([
            {
                "LogicalName": "new_custom",
                "SchemaName": "new_Custom",
                "DisplayName": {"LocalizedLabels": [{"Label": "Custom Entity"}]},
                "EntitySetName": "new_customs",
                "IsCustomEntity": True,
            }
        ]))
        result = json.loads(get_custom_entities_metadata())
        assert len(result) == 1
        assert result[0]["logical_name"] == "new_custom"
        assert result[0]["display_name"] == "Custom Entity"
        assert result[0]["is_custom"] is True

    def test_returns_error_on_failure(self, mock_requests_request):
        mock_requests_request.side_effect = Exception("API timeout")
        result = json.loads(get_custom_entities_metadata())
        assert "error" in result


# =============================================================================
# get_crm_notes
# =============================================================================

class TestGetCrmNotes:
    def test_returns_notes(self, mock_requests_request):
        mock_requests_request.return_value = MockResponse(make_crm_response([
            {"annotationid": "n1", "subject": "Note 1", "notetext": "Hello"},
        ]))
        result = get_crm_notes("2026-01-01T00:00:00Z", top=100)
        assert len(result) == 1
        assert result[0]["subject"] == "Note 1"

    def test_passes_filter(self, mock_requests_request):
        mock_requests_request.return_value = MockResponse(make_crm_response([]))
        get_crm_notes("2026-05-01T00:00:00Z")
        url = mock_requests_request.call_args[0][1]
        assert "modifiedon ge 2026-05-01T00:00:00Z" in url
        assert "$top=5000" in url


# =============================================================================
# get_crm_emails
# =============================================================================

class TestGetCrmEmails:
    def test_returns_emails(self, mock_requests_request):
        mock_requests_request.return_value = MockResponse(make_crm_response([
            {"activityid": "e1", "subject": "Hello", "sender": "a@b.com", "torecipients": "c@d.com"},
        ]))
        result = get_crm_emails("2026-01-01T00:00:00Z")
        assert result[0]["activityid"] == "e1"
        assert result[0]["sender"] == "a@b.com"
        assert result[0]["torecipients"] == "c@d.com"


# =============================================================================
# get_crm_phonecalls
# =============================================================================

class TestGetCrmPhonecalls:
    def test_returns_phonecalls(self, mock_requests_request):
        mock_requests_request.return_value = MockResponse(make_crm_response([
            {"activityid": "p1", "subject": "Call with Bob", "directioncode": True,
             "_ownerid_value": "usr1", "_regardingobjectid_value": "obj1",
             "owninguser": {"fullname": "Arthur Lee", "systemuserid": "usr1"}},
        ]))
        result = get_crm_phonecalls("2026-01-01T00:00:00Z")
        assert result[0]["activityid"] == "p1"
        assert result[0]["directioncode"] is True
        assert result[0]["_ownerid_value"] == "usr1"
        assert result[0]["owninguser"]["fullname"] == "Arthur Lee"


# =============================================================================
# get_crm_phonecalls_transcript
# =============================================================================

def _build_transcript_documentbody(messages: list) -> str:
    """Build a base64-encoded Messages_file.txt body.

    The CRM transcript format is:
      outer JSON array of objects, each with a 'Content' field
      that holds a JSON *string* of an inner message array.
    """
    outer_payload = []
    for msg in messages:
        outer_payload.append({"Content": json.dumps([msg])})
    text_content = json.dumps(outer_payload)
    return base64.b64encode(text_content.encode("utf-8")).decode("utf-8")


class TestGetCrmPhonecallsTranscript:
    TIMESTAMP = "2026-01-01T00:00:00Z"

    def test_returns_empty_when_no_annotations(self, mock_requests_request):
        mock_requests_request.return_value = MockResponse(make_crm_response([]))
        assert get_crm_phonecalls_transcript(self.TIMESTAMP) == []

    def test_skips_annotation_without_documentbody(self, mock_requests_request):
        mock_requests_request.return_value = MockResponse(make_crm_response([
            {"annotationid": "a1", "_objectid_value": "pc1", "documentbody": None},
        ]))
        assert get_crm_phonecalls_transcript(self.TIMESTAMP) == []

    def test_skips_invalid_base64(self, mock_requests_request):
        mock_requests_request.return_value = MockResponse(make_crm_response([
            {"annotationid": "a1", "_objectid_value": "pc1", "documentbody": "!!!invalid-base64!!!"},
        ]))
        assert get_crm_phonecalls_transcript(self.TIMESTAMP) == []

    def test_parses_single_message(self, mock_requests_request):
        msg = {
            "created": "2026-01-01T12:00:00Z",
            "from": {"application": {"displayName": "Agent Smith"}},
            "fromUserId": "user-001",
            "content": "Hello, this is a test",
            "contentType": "text",
            "isControlMessage": False,
        }
        doc_body = _build_transcript_documentbody([msg])
        mock_requests_request.return_value = MockResponse(make_crm_response([
            {"annotationid": "a1", "_objectid_value": "pc1", "documentbody": doc_body},
        ]))
        result = get_crm_phonecalls_transcript(self.TIMESTAMP)
        assert len(result) == 1
        entry = result[0]
        assert entry["annotation_id"] == "a1"
        assert entry["objectid"] == "pc1"
        assert entry["created"] == "2026-01-01T12:00:00Z"
        assert entry["speaker"] == "Agent Smith"
        assert entry["from_user_id"] == "user-001"
        assert entry["text"] == "Hello, this is a test"
        assert entry["content_type"] == "text"
        assert entry["is_control_message"] is False

    def test_filters_out_control_messages(self, mock_requests_request):
        msgs = [
            {"created": "2026-01-01T12:00:00Z", "from": {"application": {"displayName": "Alice"}},
             "fromUserId": "u1", "content": "Hi", "contentType": "text", "isControlMessage": False},
            {"created": "2026-01-01T12:01:00Z", "isControlMessage": True,
             "content": "<addmember>...</addmember>"},
        ]
        doc_body = _build_transcript_documentbody(msgs)
        mock_requests_request.return_value = MockResponse(make_crm_response([
            {"annotationid": "a1", "_objectid_value": "pc1", "documentbody": doc_body},
        ]))
        result = get_crm_phonecalls_transcript(self.TIMESTAMP)
        assert len(result) == 1
        assert result[0]["text"] == "Hi"

    def test_parses_multiple_messages_in_one_annotation(self, mock_requests_request):
        msgs = [
            {"created": "2026-01-01T12:00:00Z", "from": {"application": {"displayName": "Alice"}},
             "fromUserId": "u1", "content": "Hi", "contentType": "text", "isControlMessage": False},
            {"created": "2026-01-01T12:01:00Z", "from": {"application": {"displayName": "Bob"}},
             "fromUserId": "u2", "content": "Hey", "contentType": "text", "isControlMessage": False},
        ]
        doc_body = _build_transcript_documentbody(msgs)
        mock_requests_request.return_value = MockResponse(make_crm_response([
            {"annotationid": "a1", "_objectid_value": "pc1", "documentbody": doc_body},
        ]))
        result = get_crm_phonecalls_transcript(self.TIMESTAMP)
        assert len(result) == 2
        assert result[0]["speaker"] == "Alice"
        assert result[1]["speaker"] == "Bob"

    def test_parses_multiple_annotations(self, mock_requests_request):
        msg1 = {"created": "2026-01-01T12:00:00Z", "from": {"application": {"displayName": "A"}},
                "fromUserId": "u1", "content": "Msg1", "contentType": "text", "isControlMessage": False}
        msg2 = {"created": "2026-01-01T13:00:00Z", "from": {"application": {"displayName": "B"}},
                "fromUserId": "u2", "content": "Msg2", "contentType": "text", "isControlMessage": False}
        mock_requests_request.return_value = MockResponse(make_crm_response([
            {"annotationid": "a1", "_objectid_value": "pc1",
             "documentbody": _build_transcript_documentbody([msg1])},
            {"annotationid": "a2", "_objectid_value": "pc2",
             "documentbody": _build_transcript_documentbody([msg2])},
        ]))
        result = get_crm_phonecalls_transcript(self.TIMESTAMP)
        assert len(result) == 2

    def test_passes_correct_filter(self, mock_requests_request):
        mock_requests_request.return_value = MockResponse(make_crm_response([]))
        get_crm_phonecalls_transcript("2026-05-01T00:00:00Z", top=100)
        url = mock_requests_request.call_args[0][1]
        assert "filename eq 'Messages_file.txt'" in url
        assert "createdon ge 2026-05-01T00:00:00Z" in url
        assert "$orderby=createdon asc" in url
        assert "$top=100" in url

    def test_exclude_bot_filters_copilot_speaker(self, mock_requests_request):
        msgs = [
            {"created": "2026-01-01T12:00:00Z", "from": {"application": {"displayName": "Alice"}},
             "fromUserId": "u1", "content": "Hi", "isControlMessage": False},
            {"created": "2026-01-01T12:01:00Z",
             "from": {"application": {"displayName": "Copilot Call Center Voice Bot"}},
             "fromUserId": "bot1", "content": "Welcome to...", "isControlMessage": False},
        ]
        doc_body = _build_transcript_documentbody(msgs)
        mock_requests_request.return_value = MockResponse(make_crm_response([
            {"annotationid": "a1", "_objectid_value": "pc1", "documentbody": doc_body},
        ]))
        result = get_crm_phonecalls_transcript(self.TIMESTAMP, exclude_bot=True)
        assert len(result) == 1
        assert result[0]["speaker"] == "Alice"

    def test_exclude_bot_filters_customer_system_messages(self, mock_requests_request):
        msgs = [
            {"created": "2026-01-01T12:00:00Z", "from": {"application": {"displayName": "Alice"}},
             "fromUserId": "u1", "content": "Hi", "isControlMessage": False},
            {"created": "2026-01-01T12:00:00Z", "from": {"application": {"displayName": "__customer__"}},
             "content": "Any text from __customer__", "isControlMessage": False},
            {"created": "2026-01-01T12:01:00Z", "from": {"application": {"displayName": "IVR"}},
             "content": "Welcome", "isControlMessage": False},
        ]
        doc_body = _build_transcript_documentbody(msgs)
        mock_requests_request.return_value = MockResponse(make_crm_response([
            {"annotationid": "a1", "_objectid_value": "pc1", "documentbody": doc_body},
        ]))
        result = get_crm_phonecalls_transcript(self.TIMESTAMP, exclude_bot=True)
        assert len(result) == 1
        assert result[0]["speaker"] == "Alice"

    def test_exclude_bot_false_keeps_everything(self, mock_requests_request):
        msgs = [
            {"created": "2026-01-01T12:00:00Z", "from": {"application": {"displayName": "Alice"}},
             "fromUserId": "u1", "content": "Hi", "isControlMessage": False},
            {"created": "2026-01-01T12:01:00Z",
             "from": {"application": {"displayName": "Copilot Bot"}},
             "content": "Welcome", "isControlMessage": False},
        ]
        doc_body = _build_transcript_documentbody(msgs)
        mock_requests_request.return_value = MockResponse(make_crm_response([
            {"annotationid": "a1", "_objectid_value": "pc1", "documentbody": doc_body},
        ]))
        result = get_crm_phonecalls_transcript(self.TIMESTAMP, exclude_bot=False)
        assert len(result) == 2

    def test_grouped_merges_consecutive_same_speaker(self, mock_requests_request):
        msgs = [
            {"created": "2026-01-01T12:00:00Z", "from": {"application": {"displayName": "Alice"}},
             "content": "Hi", "isControlMessage": False},
            {"created": "2026-01-01T12:01:00Z", "from": {"application": {"displayName": "Alice"}},
             "content": "How are you?", "isControlMessage": False},
            {"created": "2026-01-01T12:02:00Z", "from": {"application": {"displayName": "Bob"}},
             "content": "Good", "isControlMessage": False},
            {"created": "2026-01-01T12:03:00Z", "from": {"application": {"displayName": "Alice"}},
             "content": "Great", "isControlMessage": False},
        ]
        doc_body = _build_transcript_documentbody(msgs)
        mock_requests_request.return_value = MockResponse(make_crm_response([
            {"annotationid": "a1", "_objectid_value": "pc1", "documentbody": doc_body},
        ]))
        result = get_crm_phonecalls_transcript(self.TIMESTAMP, grouped=True)
        assert len(result) == 1
        call = result[0]
        assert call["id"] == "a1"
        assert call["objectid"] == "pc1"
        assert len(call["speaker"]) == 3
        assert call["speaker"][0] == {"speaker": "Alice", "transcripts": ["Hi", "How are you?"]}
        assert call["speaker"][1] == {"speaker": "Bob", "transcripts": ["Good"]}
        assert call["speaker"][2] == {"speaker": "Alice", "transcripts": ["Great"]}

    def test_grouped_multiple_calls(self, mock_requests_request):
        msgs1 = [
            {"created": "2026-01-01T12:00:00Z", "from": {"application": {"displayName": "Alice"}},
             "content": "Hi", "isControlMessage": False},
        ]
        msgs2 = [
            {"created": "2026-01-01T13:00:00Z", "from": {"application": {"displayName": "Bob"}},
             "content": "Hello", "isControlMessage": False},
        ]
        mock_requests_request.return_value = MockResponse(make_crm_response([
            {"annotationid": "a1", "_objectid_value": "pc1",
             "documentbody": _build_transcript_documentbody(msgs1)},
            {"annotationid": "a2", "_objectid_value": "pc2",
             "documentbody": _build_transcript_documentbody(msgs2)},
        ]))
        result = get_crm_phonecalls_transcript(self.TIMESTAMP, grouped=True)
        assert len(result) == 2
        assert result[0]["id"] == "a1"
        assert result[1]["id"] == "a2"

    def test_grouped_respects_exclude_bot(self, mock_requests_request):
        msgs = [
            {"created": "2026-01-01T12:00:00Z", "from": {"application": {"displayName": "Alice"}},
             "content": "Hi", "isControlMessage": False},
            {"created": "2026-01-01T12:01:00Z",
             "from": {"application": {"displayName": "Copilot Bot"}},
             "content": "Welcome", "isControlMessage": False},
        ]
        doc_body = _build_transcript_documentbody(msgs)
        mock_requests_request.return_value = MockResponse(make_crm_response([
            {"annotationid": "a1", "_objectid_value": "pc1", "documentbody": doc_body},
        ]))
        result = get_crm_phonecalls_transcript(self.TIMESTAMP, grouped=True, exclude_bot=True)
        assert len(result) == 1
        assert len(result[0]["speaker"]) == 1
        assert result[0]["speaker"][0]["speaker"] == "Alice"
