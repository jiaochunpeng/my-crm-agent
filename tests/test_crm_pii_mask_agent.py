import pytest
import json
from unittest.mock import patch, MagicMock, ANY
from crmagent import (
    CrmConnection, AuthError, MaskMode, PiiMasker,
    load_pii_file, SYSTEMUSER_LOGIN_FIELDS,
)


FAKE_CRM_URL = "https://test.crm.dynamics.com"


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

    def test_fields_for_entity(self):
        content = "- contact:emailaddress1\n- contact:telephone1\n- account:telephone1"
        masker = PiiMasker(content, MaskMode.STAR)
        fields = masker.fields_for_entity("contact")
        assert sorted(fields) == sorted(["emailaddress1", "telephone1"])
        assert masker.fields_for_entity("account") == ["telephone1"]
        assert masker.fields_for_entity("lead") == []

    def test_entities(self):
        content = "- contact:emailaddress1\n- account:telephone1\n- contact:mobilephone"
        masker = PiiMasker(content, MaskMode.STAR)
        assert masker.entities() == ["account", "contact"]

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

    def test_preserves_systemuser_login_fields(self):
        content = "- systemuser:internalemailaddress\n- systemuser:domainname\n- systemuser:firstname"
        masker = PiiMasker(content, MaskMode.STAR)
        record = {
            "systemuserid": "abc-123",
            "internalemailaddress": "admin@contoso.com",
            "domainname": "CONTOSO\\admin",
            "firstname": "Alice",
        }
        result = masker.apply("systemuser", record)
        assert result["internalemailaddress"] == "admin@contoso.com"
        assert result["domainname"] == "CONTOSO\\admin"
        assert result["firstname"] == "A***"

    def test_preserves_systemuser_login_fields_fake_mode(self):
        content = "- systemuser:internalemailaddress\n- systemuser:firstname"
        masker = PiiMasker(content, MaskMode.FAKE)
        record = {
            "systemuserid": "abc-123",
            "internalemailaddress": "admin@contoso.com",
            "firstname": "Alice",
        }
        result = masker.apply("systemuser", record)
        assert result["internalemailaddress"] == "admin@contoso.com"
        assert result["firstname"] != "Alice"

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

    def test_fake_apply_replaces_fields(self):
        masker = PiiMasker("- contact:emailaddress1\n- contact:firstname", MaskMode.FAKE)
        record = {"emailaddress1": "john@test.com", "firstname": "John", "fullname": "John Doe"}
        result = masker.apply("contact", record)
        assert result["emailaddress1"] != "john@test.com"
        assert result["firstname"] != "John"
        assert result["fullname"] == "John Doe"


class TestCrmConnection:
    @pytest.fixture
    def mock_env_vars(self):
        import os
        env_patch = {
            "CRM_TENANT_ID": "test-tenant",
            "CRM_CLIENT_ID": "test-client",
            "CRM_CLIENT_SECRET": "test-secret",
            "CRM_URL": FAKE_CRM_URL,
        }
        with patch.dict(os.environ, env_patch, clear=False):
            yield

    def test_init_from_env(self, mock_env_vars):
        conn = CrmConnection.from_env()
        assert conn.crm_url == FAKE_CRM_URL
        assert conn.tenant_id == "test-tenant"

    def test_init_missing_env_uses_fallback_import_error(self):
        import os
        import sys
        saved = sys.modules.pop("crmagent", None)
        with patch.dict(os.environ, {}, clear=True):
            with patch.dict("sys.modules", {"crmagent": None}):
                with pytest.raises(ValueError, match="CRM_TENANT_ID"):
                    CrmConnection.from_env()
        if saved:
            sys.modules["crmagent"] = saved

    def test_get_token_caches(self, mock_env_vars):
        conn = CrmConnection.from_env()
        with patch("crmagent.ConfidentialClientApplication") as MockCCA:
            mock_app = MagicMock()
            mock_app.acquire_token_for_client.return_value = {"access_token": "tok-1"}
            MockCCA.return_value = mock_app
            token1 = conn._get_token()
            token2 = conn._get_token()
            assert token1 == "tok-1"
            assert token2 == "tok-1"
            mock_app.acquire_token_for_client.assert_called_once()

    def test_get_token_failure_raises(self, mock_env_vars):
        conn = CrmConnection.from_env()
        with patch("crmagent.ConfidentialClientApplication") as MockCCA:
            mock_app = MagicMock()
            mock_app.acquire_token_for_client.return_value = {"error_description": "bad creds"}
            MockCCA.return_value = mock_app
            with pytest.raises(AuthError):
                conn._get_token()

    def test_query_all_paginates(self, mock_env_vars):
        conn = CrmConnection.from_env()
        with patch.object(conn, "request") as mock_req:
            mock_req.side_effect = [
                {"value": [{"id": i} for i in range(5000)]},
                {"value": [{"id": 5000}]},
            ]
            result = conn.query_all("contacts", select="id")
            assert len(result) == 5001
            assert mock_req.call_count == 2

    def test_query_all_no_pagination(self, mock_env_vars):
        conn = CrmConnection.from_env()
        with patch.object(conn, "request") as mock_req:
            mock_req.return_value = {"value": [{"id": 1}, {"id": 2}]}
            result = conn.query_all("contacts")
            assert len(result) == 2
            mock_req.assert_called_once()

    def test_parse_batch_response(self, mock_env_vars):
        response = (
            "--batchresponse_abc\r\n"
            "Content-Type: multipart/mixed; boundary=changesetresponse_xyz\r\n"
            "\r\n"
            "--changesetresponse_xyz\r\n"
            "Content-Type: application/http\r\n"
            "\r\n"
            "HTTP/1.1 204 No Content\r\n"
            "OData-EntityId: (id)\r\n"
            "\r\n"
            "--changesetresponse_xyz--\r\n"
            "--batchresponse_abc--\r\n"
        )
        results = CrmConnection._parse_batch_response(response)
        assert len(results) == 1
        assert results[0]["status_code"] == 204

    def test_parse_batch_response_with_errors(self, mock_env_vars):
        response = (
            "--batchresponse_abc\r\n"
            "Content-Type: multipart/mixed; boundary=changesetresponse_xyz\r\n"
            "\r\n"
            "--changesetresponse_xyz\r\n"
            "Content-Type: application/http\r\n"
            "\r\n"
            "HTTP/1.1 204 No Content\r\n"
            "\r\n"
            "--changesetresponse_xyz\r\n"
            "Content-Type: application/http\r\n"
            "\r\n"
            "HTTP/1.1 400 Bad Request\r\n"
            "Content-Type: application/json\r\n"
            "\r\n"
            '{"error":{"code":"0x123","message":"Validation error"}}\r\n'
            "--changesetresponse_xyz--\r\n"
            "--batchresponse_abc--\r\n"
        )
        results = CrmConnection._parse_batch_response(response)
        assert len(results) == 2
        assert results[0]["status_code"] == 204
        assert results[1]["status_code"] == 400
        assert "Validation error" in str(results[1]["body"])

    def test_parse_batch_response_empty(self, mock_env_vars):
        assert CrmConnection._parse_batch_response("no boundary") == []

    def test_batch_update(self, mock_env_vars):
        conn = CrmConnection.from_env()
        with patch.object(conn, "_get_token", return_value="tok-1"), \
             patch("crmagent.requests.post") as mock_post:
            mock_response = MagicMock()
            mock_response.text = (
                "--batchresponse_abc\r\n"
                "Content-Type: multipart/mixed; boundary=changesetresponse_xyz\r\n"
                "\r\n"
                "--changesetresponse_xyz\r\n"
                "Content-Type: application/http\r\n"
                "\r\n"
                "HTTP/1.1 204 No Content\r\n"
                "\r\n"
                "--changesetresponse_xyz--\r\n"
                "--batchresponse_abc--\r\n"
            )
            mock_response.status_code = 200
            mock_response.raise_for_status = MagicMock()
            mock_post.return_value = mock_response

            updates = [("id-1", {"firstname": "J***"}), ("id-2", {"firstname": "B***"})]
            results = conn.batch_update("contacts", updates)

            assert len(results) == 1
            assert results[0]["status_code"] == 204
            mock_post.assert_called_once()

            call_args = mock_post.call_args
            assert call_args[0][0].endswith("/$batch")
            assert "multipart/mixed; boundary=batch_" in call_args[1]["headers"]["Content-Type"]
            assert "PATCH contacts(id-1)" in call_args[1]["data"]
            assert "PATCH contacts(id-2)" in call_args[1]["data"]


class TestLoadPiiFile:
    def test_load_pii_file_exists(self):
        import tempfile, os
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


class TestMaskPiiEntity:
    @pytest.fixture
    def mock_env_vars(self):
        import os
        with patch.dict(os.environ, {
            "CRM_TENANT_ID": "test-tenant",
            "CRM_CLIENT_ID": "test-client",
            "CRM_CLIENT_SECRET": "test-secret",
            "CRM_URL": FAKE_CRM_URL,
        }, clear=False):
            yield

    @pytest.fixture
    def mock_pii_file(self, tmp_path):
        pii_file = tmp_path / "pii-fields.md"
        pii_file.write_text("- contact:emailaddress1\n- contact:telephone1")
        return str(pii_file)

    @pytest.fixture
    def conn(self, mock_env_vars):
        conn = CrmConnection.from_env()
        return conn

    def test_no_pii_file_returns_error(self, mock_env_vars):
        from crmagent import mask_pii_entity
        result = mask_pii_entity("contact", pii_file="/nonexistent/path.md")
        assert "not found" in result

    def test_no_pii_fields_for_entity(self, mock_env_vars, tmp_path):
        pii_file = tmp_path / "pii-fields.md"
        pii_file.write_text("- account:telephone1")
        from crmagent import mask_pii_entity
        result = mask_pii_entity("contact", pii_file=str(pii_file))
        assert "No PII fields configured" in result

    def _make_request_stub(self, records):
        """Return a function that stubs _request based on path content."""
        def _stub(method, path, **kwargs):
            if "EntityDefinitions" in path and "$select=EntitySetName" in path:
                return {"EntitySetName": "contacts"}
            if "EntityDefinitions" in path and "$expand=Attributes" in path:
                return {"Attributes": [{"LogicalName": "contactid", "AttributeType": "PrimaryId"}]}
            return {"value": records}
        return _stub

    def test_no_records_found(self, conn, mock_pii_file):
        from crmagent import mask_pii_entity, CrmConnection
        with patch.object(CrmConnection, "from_env", return_value=conn), \
             patch.object(conn, "request", side_effect=self._make_request_stub([])):
            result = mask_pii_entity("contact", pii_file=mock_pii_file)
            assert "No records found" in result

    def test_dry_run_previews_changes(self, conn, mock_pii_file):
        from crmagent import mask_pii_entity, CrmConnection
        records = [
            {"contactid": "c1", "emailaddress1": "alice@test.com", "telephone1": "0412345678"},
            {"contactid": "c2", "emailaddress1": "bob@test.com", "telephone1": "0498765432"},
        ]
        with patch.object(CrmConnection, "from_env", return_value=conn), \
             patch.object(conn, "request", side_effect=self._make_request_stub(records)):
            result = mask_pii_entity("contact", dry_run=True, pii_file=mock_pii_file)
            assert "DRY RUN" in result
            assert "alice@test.com" in result
            assert "a***@test.com" in result
            assert "041*******" in result
            assert "Records with changes: 2" in result

    def test_batch_update_applied(self, conn, mock_pii_file):
        from crmagent import mask_pii_entity, CrmConnection
        records = [
            {"contactid": "c1", "emailaddress1": "alice@test.com", "telephone1": "0412345678"},
        ]
        with patch.object(CrmConnection, "from_env", return_value=conn), \
             patch.object(conn, "request", side_effect=self._make_request_stub(records)), \
             patch.object(conn, "batch_update") as mock_batch:
            mock_batch.return_value = [{"status_code": 204, "body": {}}]
            result = mask_pii_entity("contact", dry_run=False, pii_file=mock_pii_file)
            assert "COMPLETED" in result
            assert "Records with changes: 1" in result
            mock_batch.assert_called_once()

    def test_batch_update_error_handling(self, conn, mock_pii_file):
        from crmagent import mask_pii_entity, CrmConnection
        records = [
            {"contactid": "c1", "emailaddress1": "alice@test.com", "telephone1": "0412345678"},
        ]
        with patch.object(CrmConnection, "from_env", return_value=conn), \
             patch.object(conn, "request", side_effect=self._make_request_stub(records)), \
             patch.object(conn, "batch_update") as mock_batch:
            mock_batch.return_value = [{"status_code": 400, "body": {"error": {"message": "Bad request"}}}]
            result = mask_pii_entity("contact", dry_run=False, pii_file=mock_pii_file)
            assert "Errors (1)" in result
            assert "400" in result


class TestMaskPiiAll:
    @pytest.fixture
    def mock_env_vars(self):
        import os
        with patch.dict(os.environ, {
            "CRM_TENANT_ID": "test-tenant",
            "CRM_CLIENT_ID": "test-client",
            "CRM_CLIENT_SECRET": "test-secret",
            "CRM_URL": FAKE_CRM_URL,
        }, clear=False):
            yield

    def test_no_pii_file(self, mock_env_vars):
        from crmagent import mask_pii_all
        result = mask_pii_all(pii_file="/nonexistent/path.md")
        assert "not found" in result

    def test_runs_all_entities(self, mock_env_vars, tmp_path):
        pii_file = tmp_path / "pii-fields.md"
        pii_file.write_text("- contact:emailaddress1\n- account:telephone1")

        from crmagent import mask_pii_all
        with patch("crmagent.mask_pii_entity") as mock_entity:
            mock_entity.return_value = "Entity done"
            result = mask_pii_all(pii_file=str(pii_file))
            assert mock_entity.call_count == 2
            assert mock_entity.call_args_list[0][1]["entity_name"] == "account"
            assert mock_entity.call_args_list[1][1]["entity_name"] == "contact"


class TestSystemUserLoginFields:
    def test_systemuser_login_fields_constant(self):
        assert "internalemailaddress" in SYSTEMUSER_LOGIN_FIELDS
        assert "domainname" in SYSTEMUSER_LOGIN_FIELDS
        assert len(SYSTEMUSER_LOGIN_FIELDS) == 2


class TestMaskPiiEntitySystemUser:
    @pytest.fixture
    def mock_env_vars(self):
        import os
        with patch.dict(os.environ, {
            "CRM_TENANT_ID": "test-tenant",
            "CRM_CLIENT_ID": "test-client",
            "CRM_CLIENT_SECRET": "test-secret",
            "CRM_URL": FAKE_CRM_URL,
        }, clear=False):
            yield

    @pytest.fixture
    def conn(self, mock_env_vars):
        return CrmConnection.from_env()

    def test_systemuser_login_fields_never_sent_to_batch(self, conn, tmp_path):
        pii_file = tmp_path / "pii-fields.md"
        pii_file.write_text("- systemuser:internalemailaddress\n- systemuser:domainname\n- systemuser:firstname")

        from crmagent import mask_pii_entity, CrmConnection

        def _stub(method, path, **kwargs):
            if "EntityDefinitions" in path and "$select=EntitySetName" in path:
                return {"EntitySetName": "systemusers"}
            if "EntityDefinitions" in path and "$expand=Attributes" in path:
                return {"Attributes": [{"LogicalName": "systemuserid", "AttributeType": "PrimaryId"}]}
            return {"value": [
                {
                    "systemuserid": "u1",
                    "internalemailaddress": "admin@contoso.com",
                    "domainname": "CONTOSO\\admin",
                    "firstname": "Alice",
                },
            ]}

        with patch.object(CrmConnection, "from_env", return_value=conn), \
             patch.object(conn, "request", side_effect=_stub), \
             patch.object(conn, "batch_update") as mock_batch:
            mock_batch.return_value = [{"status_code": 204, "body": {}}]

            result = mask_pii_entity("systemuser", dry_run=False, pii_file=str(pii_file))
            assert "Login fields preserved" in result
            assert "Records with changes: 1" in result

            call_args = mock_batch.call_args
            if call_args:
                updates = call_args[0][1]
                for record_id, update_data in updates:
                    assert "internalemailaddress" not in update_data
                    assert "domainname" not in update_data
                    assert "firstname" in update_data
