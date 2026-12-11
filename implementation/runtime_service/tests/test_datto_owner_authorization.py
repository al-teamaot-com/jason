"""Isolated Datto Owner/Root authority integration and fail-closed tests."""
from __future__ import annotations

import json
import os
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from connectors.core.contracts import ConnectorContext, ConnectorRequest, ConnectorAuthorizationError
from kernel.identity_authority import IdentityRecord
from kernel.owner_authorization_policy import OwnerPolicy
from jason_runtime import datto_owner_authority as auth
from jason_runtime import datto_owner_runtime as runtime
from kernel.capabilities import CapabilityLifecycle, CapabilityRegistryService, InMemoryCapabilityRegistry
from kernel.execution_providers import (
    ExecutionProviderRegistryService, InMemoryExecutionProviderRegistry, ProviderLifecycle,
)


OWNER = OwnerPolicy(
    enabled=True, organization="aot",
    tenant="f7054323-d52b-4863-8c2f-1898f0b6077c",
    owner_oid="bee80bdc-ffb0-4c50-b453-c09d4d411f5f",
    owner_principal="person-entra-bee80bdcffb04c50b453c09d4d411f5f",
    microsoft_admin_oid="c848022d-e13b-4457-84b0-e2f5c00dcaf6",
)
GROUP = "214d9ad6-848c-46e4-8e9e-4e2e0a625f02"
USER = "a1e9cf92-7782-4cb4-a898-5a95534d4fd2"
PRINCIPAL = "person-entra-" + USER.replace("-", "")
CONFIG = json.loads((Path(__file__).resolve().parents[3] / "config" / "datto-owner-api-policy.json").read_text())


class FakeBindings:
    def __init__(self):
        self.map = {
            OWNER.owner_oid: OWNER.owner_principal,
            USER: PRINCIPAL,
        }

    def find(self, *, microsoft_tenant_id, microsoft_object_id):
        if microsoft_tenant_id != OWNER.tenant:
            return None
        principal = self.map.get(microsoft_object_id)
        return None if principal is None else SimpleNamespace(
            status="active", client_id=None, jason_identity_id=principal,
        )


class FakeIdentityStore:
    def get(self, principal):
        if principal not in (OWNER.owner_principal, PRINCIPAL):
            return None
        return IdentityRecord(
            identity_id=principal, identity_type="human",
            organization_id="aot", status="active",
        )


class FakeGraph:
    active = True
    direct_member = True

    def read_group(self, *, tenant_id, group_id):
        return {
            "id": GROUP, "displayName": "AOT_Jason_Owners",
            "securityEnabled": True, "mailEnabled": False,
            "isAssignableToRole": False, "onPremisesSyncEnabled": False,
            "groupTypes": [],
        } if self.active else None

    def read_user(self, *, tenant_id, user_id):
        return {"id": user_id, "accountEnabled": self.active}

    def is_member(self, *, tenant_id, group_id, user_id):
        return self.direct_member


def activated_policy():
    value = deepcopy(CONFIG)
    value["enabled"] = True
    return auth.validate_policy(value, OWNER)


def verifier(reader=None, policy=activated_policy()):
    return auth.DattoOwnerGroupVerifier(
        reader=reader or FakeGraph(), bindings=FakeBindings(),
        identities=FakeIdentityStore(),
        owner_reader=lambda: OWNER, policy_reader=lambda owner: policy,
    )


class AuthorityTests(TestCase):
    def test_disabled_root_source_and_missing_policy_are_not_runtime_grants(self):
        self.assertFalse(CONFIG["enabled"])
        self.assertFalse(auth.validate_policy(CONFIG, OWNER).enabled)
        with patch.object(auth, "POLICY_PATH", Path("/root/never-present-datto-policy-123456")):
            with self.assertRaises(PermissionError):
                auth.read_datto_policy(OWNER)

    def test_owner_policy_rejects_local_endpoint_denylist_and_tenant_drift(self):
        # The API account's Datto Security Level, not a Jason per-endpoint
        # denylist, governs which documented vendor operations are permitted.
        self.assertNotIn("denied_operations", CONFIG)
        modified = deepcopy(CONFIG)
        modified["enabled"] = True
        modified["denied_operations"] = ["deleteSiteVariable"]
        with self.assertRaises(PermissionError):
            auth.validate_policy(modified, OWNER)
        modified = deepcopy(CONFIG)
        modified["owner_group_object_id"] = OWNER.owner_oid
        with self.assertRaises(PermissionError):
            auth.validate_policy(modified, OWNER)
        modified = deepcopy(CONFIG)
        modified["microsoft_tenant_id"] = "beea9bdc-ffb0-4c50-b453-c09d4d411f5f"
        with self.assertRaises(PermissionError):
            auth.validate_policy(modified, OWNER)

    def test_canonical_owner_requires_live_bound_identity_and_excludes_admin(self):
        v = verifier()
        self.assertEqual(v.verify(
            principal=OWNER.owner_principal, organization="aot", client_id=None,
        ), "owner")
        with self.assertRaises(PermissionError):
            v.verify(principal=OWNER.owner_principal,
                     organization="aot", client_id="client-a")
        with self.assertRaises(PermissionError):
            v.verify(principal="person-entra-" + OWNER.microsoft_admin_oid.replace("-", ""),
                     organization="aot", client_id=None)

    def test_direct_group_membership_and_revocation(self):
        graph = FakeGraph()
        v = verifier(reader=graph)
        self.assertEqual(v.verify(
            principal=PRINCIPAL, organization="aot", client_id=None,
        ), "group:entra:" + GROUP)
        graph.direct_member = False
        with self.assertRaises(PermissionError):
            v.verify(principal=PRINCIPAL, organization="aot", client_id=None)
        graph.direct_member = True
        graph.active = False
        with self.assertRaises(PermissionError):
            v.verify(principal=PRINCIPAL, organization="aot", client_id=None)

    def test_group_resolver_checks_entra_and_leaves_other_providers_unchanged(self):
        v = verifier()
        original = SimpleNamespace(subjects_for=lambda *, request, identity: ("original",))
        combined = auth.ScopedOwnerGroupResolver(previous=original, datto=v)
        req = SimpleNamespace(
            capability=auth.CAPABILITY, principal_id=PRINCIPAL,
            organization_id="aot", client_id=None,
            authentication_assurance="entra-oauth-bearer",
        )
        identity = FakeIdentityStore().get(PRINCIPAL)
        self.assertEqual(combined.subjects_for(request=req, identity=identity),
                         ("group:entra:" + GROUP,))
        with self.assertRaises(PermissionError):
            combined.subjects_for(request=SimpleNamespace(
                **{**vars(req), "authentication_assurance": "unverified"}
            ), identity=identity)
        self.assertEqual(combined.subjects_for(
            request=SimpleNamespace(**{**vars(req), "capability": "service.entity.mutate"}),
            identity=identity), ("original",))

    def test_generic_owner_policy_does_not_duplicate_vendor_permissions(self):
        v = verifier()
        context = ConnectorContext(
            correlation_id="test", principal_id=PRINCIPAL,
            organization_id="aot", client_id=None,
            capability=auth.PROVIDER_CAPABILITY, mode="execute",
        )
        # All documented operation identities are eligible to enter the
        # approval path; the Datto account decides execution permissions.
        for operation_id, method in (
            ("setUdfFields", "POST"),
            ("resetApiKeys", "POST"),
            ("createQuickJob", "POST"),
            ("updateProxy", "POST"),
            ("deleteProxy", "DELETE"),
            ("deleteSiteVariable", "DELETE"),
        ):
            self.assertTrue(v.operation_authority(
                context, SimpleNamespace(operation_id=operation_id, method=method),
            ))
        self.assertFalse(v.operation_authority(
            context, SimpleNamespace(operation_id="missing", method="TRACE"),
        ))
        disabled = auth.validate_policy(CONFIG, OWNER)
        self.assertFalse(verifier(policy=disabled).operation_authority(
            context, SimpleNamespace(operation_id="deleteProxy", method="DELETE"),
        ))

    def test_group_access_revoked_between_prepare_and_execution_is_denied(self):
        from jason_runtime.datto_owner_api import DattoRmmOwnerOpenAPIConnector
        from implementation.runtime_service.tests.test_datto_owner_openapi import (
            Secrets, Audit, Transport,
        )
        graph = FakeGraph()
        v = verifier(reader=graph)
        connector = DattoRmmOwnerOpenAPIConnector(
            secrets=Secrets(), transport=Transport(), audit=Audit(),
            owner_authority=v.connector_authority,
            operation_authority=v.operation_authority,
        )
        request = ConnectorRequest(
            context=ConnectorContext(
                correlation_id="synthetic-test", principal_id=PRINCIPAL,
                organization_id="aot", client_id=None,
                capability=auth.PROVIDER_CAPABILITY, mode="execute",
            ),
            arguments={"operation_id": "getSites"},
        )
        with patch("jason_runtime.datto_owner_api.acquire_access_token",
                   return_value=SimpleNamespace(token_type="Bearer", access_token="synthetic")):
            plan = connector.prepare_governed_execution(request)
            self.assertEqual(plan.action_method, "GET")
            graph.direct_member = False
            with self.assertRaises(ConnectorAuthorizationError):
                connector.execute_governed_execution(plan)

    def test_source_activation_with_synthetic_root_and_existing_credential_paths(self):
        now = datetime(2026, 12, 11, tzinfo=timezone.utc)
        capabilities = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
        providers = ExecutionProviderRegistryService(registry=InMemoryExecutionProviderRegistry())
        with patch.dict(os.environ, {runtime.PROFILE_ENV: runtime.PROFILE}), patch.object(
            runtime, "read_datto_policy", return_value=activated_policy()
        ), patch.object(runtime.Path, "is_file", return_value=True):
            state = runtime.register_foundation(
                capabilities=capabilities, providers=providers, now=now,
            )
        self.assertTrue(state.enabled)
        self.assertEqual(capabilities.get(
            capability_name=auth.CAPABILITY, version="1.0",
        ).lifecycle_status, CapabilityLifecycle.ACTIVE)
        self.assertEqual(providers.get(runtime.PROVIDER_ID).lifecycle_status,
                         ProviderLifecycle.AVAILABLE)

    def test_owner_api_reuses_existing_datto_rw_credential_without_new_identity(self):
        from connectors.core.openbao_secrets import DEFAULT_MAPPINGS, DEFAULT_FIELDS
        from connectors.datto_rmm.execution_identity import (
            DATTO_RMM_EXECUTION_LOGICAL_SECRET, DATTO_RMM_READONLY_LOGICAL_SECRET,
            DattoRmmExecutionIdentityContainment,
        )
        self.assertEqual(runtime.DATTO_OWNER_LOGICAL_SECRET, DATTO_RMM_EXECUTION_LOGICAL_SECRET)
        self.assertNotEqual(runtime.DATTO_OWNER_LOGICAL_SECRET, DATTO_RMM_READONLY_LOGICAL_SECRET)
        self.assertEqual(runtime.DATTO_OWNER_KV_PATH,
                         "secret/data/connectors/datto-rmm/production/execution")
        self.assertEqual(DEFAULT_MAPPINGS[runtime.DATTO_OWNER_LOGICAL_SECRET],
                         runtime.DATTO_OWNER_KV_PATH)
        self.assertEqual(DEFAULT_FIELDS[runtime.DATTO_OWNER_LOGICAL_SECRET],
                         frozenset({"api_url", "api_key", "api_secret"}))
        self.assertEqual(runtime.DATTO_OWNER_ROLE_ENV,
                         "JASON_DATTO_EXECUTION_OPENBAO_ROLE_ID_PATH")
        self.assertEqual(runtime.DATTO_OWNER_SECRET_ENV,
                         "JASON_DATTO_EXECUTION_OPENBAO_SECRET_ID_PATH")
        self.assertEqual(str(runtime.DATTO_OWNER_ROLE_PATH),
                         "/run/jason-secrets/openbao/datto-rmm-execution/role_id")
        self.assertEqual(str(runtime.DATTO_OWNER_SECRET_PATH),
                         "/run/jason-secrets/openbao/datto-rmm-execution/secret_id")
        # Reuse must not silently change Datto's existing API security level.
        self.assertFalse(DattoRmmExecutionIdentityContainment.__dataclass_fields__[
            "site_administration_allowed"
        ].default)
        self.assertFalse(DattoRmmExecutionIdentityContainment.__dataclass_fields__[
            "user_administration_allowed"
        ].default)
        now = datetime(2026, 12, 11, tzinfo=timezone.utc)
        capabilities = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
        providers = ExecutionProviderRegistryService(registry=InMemoryExecutionProviderRegistry())
        with patch.dict(os.environ, {
            runtime.PROFILE_ENV: runtime.PROFILE,
            runtime.DATTO_OWNER_ROLE_ENV: "/nonexistent/execution/role_id",
            runtime.DATTO_OWNER_SECRET_ENV: "/nonexistent/execution/secret_id",
        }), patch.object(runtime, "read_datto_policy", return_value=activated_policy()):
            with self.assertRaisesRegex(PermissionError, "EXISTING_RW_IDENTITY_NOT_MOUNTED"):
                runtime.register_foundation(
                    capabilities=capabilities, providers=providers, now=now,
                )

    def test_owner_invoker_uses_existing_rw_api_openbao_mapping(self):
        from implementation.runtime_service.tests.test_datto_owner_openapi import (
            Audit, Transport,
        )
        with patch("jason_runtime.datto_owner_runtime.OpenBaoSecretResolver") as resolver:
            invoker = runtime.build_invoker(
                openbao_url="https://openbao.internal",
                transport=Transport(), audit=Audit(), verifier=verifier(),
            )
        settings = resolver.call_args.kwargs
        self.assertEqual(settings["role_id_path"], runtime.DATTO_OWNER_ROLE_PATH)
        self.assertEqual(settings["secret_id_path"], runtime.DATTO_OWNER_SECRET_PATH)
        self.assertEqual(settings["mappings"], {
            runtime.DATTO_OWNER_LOGICAL_SECRET: runtime.DATTO_OWNER_KV_PATH,
        })
        self.assertEqual(settings["allowed_fields"], {
            runtime.DATTO_OWNER_LOGICAL_SECRET: frozenset({
                "api_url", "api_key", "api_secret",
            }),
        })
        self.assertEqual(set(invoker.connectors), {runtime.PROVIDER_ID})
        self.assertEqual(set(invoker.provider_capability_map), {
            (runtime.PROVIDER_ID, runtime.CAPABILITY),
        })

    def test_no_activation_without_exact_profile_and_root(self):
        now = datetime(2026, 12, 11, tzinfo=timezone.utc)
        capabilities = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
        providers = ExecutionProviderRegistryService(registry=InMemoryExecutionProviderRegistry())
        with patch.dict(os.environ, {runtime.PROFILE_ENV: ""}):
            state = runtime.register_foundation(
                capabilities=capabilities, providers=providers, now=now,
            )
        self.assertFalse(state.enabled)
        self.assertEqual(capabilities.get(
            capability_name=auth.CAPABILITY, version="1.0",
        ).lifecycle_status, CapabilityLifecycle.BUILDING)
        self.assertEqual(providers.get(runtime.PROVIDER_ID).lifecycle_status,
                         ProviderLifecycle.PLANNED)
        with patch.dict(os.environ, {runtime.PROFILE_ENV: runtime.PROFILE}), patch.object(
            runtime, "read_datto_policy", side_effect=PermissionError("not activated")
        ):
            with self.assertRaises(PermissionError):
                runtime.owner_api_enabled()

    def test_exact_jkd_owner_and_group_grants_require_approval_and_are_idempotent(self):
        class Grants:
            def __init__(self):
                self.items = {}
            def get(self, key):
                return self.items.get(key)
            def put(self, item):
                self.items[item.grant_id] = item
        grants = Grants()
        authority = SimpleNamespace(grants=grants)
        with patch.object(auth, "read_policy", return_value=OWNER), patch.object(
            auth, "read_datto_policy", return_value=activated_policy(),
        ):
            self.assertTrue(auth.ensure_datto_owner_grants(authority))
            self.assertFalse(auth.ensure_datto_owner_grants(authority))
        self.assertEqual(len(grants.items), 2)
        self.assertTrue(all(item.capability == auth.CAPABILITY
                            and item.approval_required
                            and item.client_id is None
                            and item.permission.value == "execute"
                            for item in grants.items.values()))
        first = next(iter(grants.items))
        grants.items[first] = replace(grants.items[first], approval_required=False)
        with patch.object(auth, "read_policy", return_value=OWNER), patch.object(
            auth, "read_datto_policy", return_value=activated_policy(),
        ):
            with self.assertRaises(PermissionError):
                auth.ensure_datto_owner_grants(authority)

    def test_owner_api_deploy_reuses_existing_mount_and_rollback_disables_profile(self):
        root = Path(__file__).resolve().parents[3]
        deploy = (root / "infrastructure/jason-mcp/production-deploy.sh").read_text()
        existing_policy = (root / "deploy/openbao/config/jason-datto-rmm-execution-policy.hcl").read_text()
        self.assertIn('if [ "$IMAGE" = "jason-mcp:rollback-current" ]; then\n  DRMM_OWNER_API_PROFILE=""', deploy)
        self.assertIn('DRMM_OWNER_API_PROFILE="${JASON_DATTO_OWNER_API_PROFILE:-}"', deploy)
        self.assertIn('--set-env "JASON_DATTO_OWNER_API_PROFILE=$DRMM_OWNER_API_PROFILE"', deploy)
        self.assertNotIn("datto-rmm-owner-approle", deploy)
        self.assertNotIn("/run/jason-secrets/openbao/datto-rmm-owner/", deploy)
        self.assertNotIn("DRMM_OWNER_API_ARGS", deploy)
        self.assertFalse((root / "deploy/openbao/config/jason-datto-rmm-owner-api-policy.hcl").exists())
        self.assertIn("secret/data/connectors/datto-rmm/production/execution", existing_policy)
        self.assertIn('capabilities = ["read"]', existing_policy)

    def test_missing_owner_binding_fails_even_for_canonical_owner(self):
        verifier_without_bindings = auth.DattoOwnerGroupVerifier(
            reader=FakeGraph(), bindings=None, identities=FakeIdentityStore(),
            owner_reader=lambda: OWNER, policy_reader=lambda owner: activated_policy(),
        )
        with self.assertRaises(PermissionError):
            verifier_without_bindings.verify(
                principal=OWNER.owner_principal, organization="aot", client_id=None,
            )

    def test_resolver_fails_closed_with_disabled_policy(self):
        v = verifier(policy=auth.validate_policy(CONFIG, OWNER))
        with self.assertRaises(PermissionError):
            # The fixed Root loader rejects a disabled policy. Runtime cannot
            # be trusted to generate a successful grant from source JSON.
            with patch.object(auth, "read_policy", return_value=OWNER), patch.object(
                auth, "POLICY_PATH", Path("/etc/never-installed-datto/owner.json"),
            ):
                auth.read_datto_policy(OWNER)


if __name__ == "__main__":
    import unittest
    unittest.main()
