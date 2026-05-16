import pytest
from unittest.mock import patch, MagicMock
from tests.conftest import FAKE_SOURCE_CRM, FAKE_TARGET_CRM
from crm_copy_agent import CrmConnection, AuthError, EntityDependencyResolver, AnchorMapper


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

    def test_include_all_by_default(self):
        metadata = {
            "account": {"ManyToOneRelationships": [], "IsCustomEntity": False},
        }
        resolver = EntityDependencyResolver(metadata)
        assert "account" in resolver.forward_order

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
        with patch.object(source, "query_all") as mock_src, \
             patch.object(source, "get_entity_set_name", return_value="organizations") as mock_src_esn, \
             patch.object(target, "query_all") as mock_tgt, \
             patch.object(target, "get_entity_set_name", return_value="organizations") as mock_tgt_esn:
            mock_src.return_value = [{"organizationid": "src-org-guid", "name": "Org1"}]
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
        with patch.object(source, "query_all") as mock_src, \
             patch.object(source, "get_entity_set_name", side_effect=["organizations", "businessunits"]), \
             patch.object(target, "query_all") as mock_tgt, \
             patch.object(target, "get_entity_set_name", side_effect=["organizations", "businessunits"]):
            mock_src.side_effect = [
                [{"organizationid": "src-org"}],
                [{"businessunitid": "src-bu"}],
            ]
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
        with patch.object(source, "query_all") as mock_src, \
             patch.object(source, "get_entity_set_name", return_value="organizations"), \
             patch.object(target, "query_all") as mock_tgt, \
             patch.object(target, "get_entity_set_name", return_value="organizations"):
            mock_src.return_value = [{"organizationid": "src-org"}]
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
        with patch.object(source, "query_all") as mock_src, \
             patch.object(source, "get_entity_set_name", return_value="organizations"), \
             patch.object(target, "query_all") as mock_tgt, \
             patch.object(target, "get_entity_set_name", return_value="organizations"):
            mock_src.return_value = [{"organizationid": "src-org"}]
            mock_tgt.return_value = [{"organizationid": "tgt-org"}]
            mapper = AnchorMapper(source, target, config)
            metadata = {"resolved_fks": {}}
            record = {"name": "Test", "ownerid": "some-guid"}
            mapper.remap(record, metadata)
            assert record["ownerid"] == "some-guid"
