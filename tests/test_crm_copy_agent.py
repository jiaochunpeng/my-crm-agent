import pytest
from unittest.mock import patch, MagicMock
from tests.conftest import FAKE_SOURCE_CRM, FAKE_TARGET_CRM
from crm_copy_agent import CrmConnection, AuthError, EntityDependencyResolver, AnchorMapper, PiiMasker, MaskMode, CopyOrchestrator, run_crm_copy, load_pii_file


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
        with patch.object(source, "query_all") as mock_query:
            orch.copy_entity("organization")
            mock_query.assert_not_called()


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


class TestMain:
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

    def test_run_crm_copy_full_flow(self, mock_env_vars):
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
            run_crm_copy(mask_pii=False, mask_mode="star")
            MockOrch.assert_called_once()
            mock_orch_instance.truncate_target.assert_called_once()
            mock_orch_instance.run.assert_called_once()
            mock_orch_instance.reassign_roles.assert_called_once()
