import pytest
from unittest.mock import patch, MagicMock
from tests.conftest import FAKE_SOURCE_CRM, FAKE_TARGET_CRM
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
            sent_data = mock_req.call_args[1]["data"]
            assert sent_data["Targets"][0]["@odata.type"] == "Microsoft.Dynamics.CRM.Account"
            assert "@odata.type" not in targets[0], "should not mutate input"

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
