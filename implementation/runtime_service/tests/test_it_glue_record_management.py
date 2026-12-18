"""IT Glue named write registry and trusted existing client boundary tests."""
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from connectors.core.contracts import ConnectorAuthorizationError, ConnectorContext
from kernel.capabilities import (
    CapabilityLifecycle, CapabilityRegistryService,
    InMemoryCapabilityRegistry,
)
from kernel.client_boundaries import BoundaryStatus
from kernel.execution_providers import (
    ExecutionProviderRegistryService, InMemoryExecutionProviderRegistry,
    ProviderLifecycle,
)
from jason_runtime.it_glue_record_management import (
    CANONICAL_CAPABILITIES, BASE_CANONICAL_CAPABILITIES, PROFILE_ENV, PROFILE_VALUE,
    CONTENT_PROFILE_VALUE, ATTACHMENT_PROFILE_VALUE, NOTES_PROFILE_VALUE, CRUD_PROFILE_VALUE,
    NOTES_CANONICAL_CAPABILITIES, CRUD_CANONICAL_CAPABILITIES, LEGACY_CANONICAL_CAPABILITIES,
    CONTENT_CANONICAL_CAPABILITIES, ATTACHMENT_CANONICAL_CAPABILITIES,
    ItGlueWriteActivationError, ValidatedClientItGlueWriteAuthority,
    build_it_glue_write_invoker, current_msa_write_gate_from_environment,
    build_current_it_glue_msa_verifier, MSA_GATE_PROFILE_ENV,
    MSA_GATE_PROFILE, MSA_POLICY_PATH_ENV, MSA_READER_ID_ENV,
    register_it_glue_write_foundation,
    register_it_glue_write_invoker, PROVIDER_ID,
)


class Bindings:
    def __init__(self):
        self.active = True

    def find_active_by_jason_identity(self, *, jason_identity_id):
        if self.active and jason_identity_id == "technician":
            return SimpleNamespace(email_address="technician@teamaot.com")
        return None


class Boundaries:
    def __init__(self):
        self.status = BoundaryStatus.VALIDATED
        self.client = "client-aot-internal"
        self.org = "81"
        self.reverse_client = "client-aot-internal"
        self.reverse_id = "binding-1"
        self.validated = True

    def find_active_for_client(self, *, client_id, provider):
        assert provider == "it_glue"
        if client_id != self.client:
            return None
        return SimpleNamespace(
            id="binding-1", provider="it_glue", client_id=client_id,
            external_tenant_id=self.org, status=self.status,
            validated_at=datetime.now(timezone.utc) if self.validated else None)

    def find_active_for_external_tenant(self, *, provider, external_tenant_id):
        assert provider == "it_glue"
        if str(external_tenant_id) != str(self.org):
            return None
        return SimpleNamespace(
            id=self.reverse_id, client_id=self.reverse_client,
            status=self.status,
        )


def context(principal="technician", client="client-aot-internal"):
    return ConnectorContext(
        correlation_id="test", principal_id=principal,
        organization_id="aot", client_id=client,
        capability="it_glue.document.update", mode="execute",
    )


class MsaVerifier:
    def __init__(self, permitted=True):
        self.permitted = permitted
        self.calls = []

    def verified_msa_client(self, *, client_id, itglue_org_id):
        self.calls.append((client_id, itglue_org_id))
        return self.permitted


def test_managed_client_write_requires_current_msa_and_native_psa_proof():
    boundaries = Boundaries()
    boundaries.client = boundaries.reverse_client = "101"
    no_gate = ValidatedClientItGlueWriteAuthority(Bindings(), boundaries)
    with pytest.raises(ConnectorAuthorizationError, match="ACTIVE_MSA_AND_PSA"):
        no_gate.require_authorized(context(client="101"))
    refused = MsaVerifier(False)
    with pytest.raises(ConnectorAuthorizationError, match="ACTIVE_MSA_AND_PSA"):
        ValidatedClientItGlueWriteAuthority(
            Bindings(), boundaries, refused
        ).organization_id_for_client(client_id="101")
    assert refused.calls == [("101", 81)]
    authorized = MsaVerifier(True)
    authority = ValidatedClientItGlueWriteAuthority(
        Bindings(), boundaries, authorized)
    authority.require_authorized(context(client="101"))
    assert authority.organization_id_for_client(client_id="101") == 81
    assert authorized.calls == [("101", 81), ("101", 81)]


def test_non_msa_customers_without_approved_internal_exception_rejected():
    boundaries = Boundaries()
    boundaries.client = boundaries.reverse_client = "other-client"
    authority = ValidatedClientItGlueWriteAuthority(Bindings(), boundaries)
    with pytest.raises(ConnectorAuthorizationError, match="NON_MSA_CLIENT_DENIED"):
        authority.require_authorized(context(client="other-client"))


def registry():
    return (
        CapabilityRegistryService(registry=InMemoryCapabilityRegistry()),
        ExecutionProviderRegistryService(registry=InMemoryExecutionProviderRegistry()),
    )


def test_disabled_profile_registers_only_building_and_planned(monkeypatch):
    monkeypatch.delenv(PROFILE_ENV, raising=False)
    caps, providers = registry()
    state = register_it_glue_write_foundation(
        capabilities=caps, providers=providers, now=datetime.now(timezone.utc))
    assert state.enabled is False
    assert state.capability_names == ()
    for name in CANONICAL_CAPABILITIES:
        c = caps.get(capability_name=name, version="1.0")
        assert c.lifecycle_status is CapabilityLifecycle.BUILDING
        assert c.approval.required
        assert c.maximum_attempts == 1
        assert c.tenant_isolation_required
        assert c.client_isolation_required is (c.metadata["mutation_scope"] == "client_record")
        assert c.metadata["mcp_action_enabled"] == "true"
    assert providers.get(PROVIDER_ID).lifecycle_status is ProviderLifecycle.PLANNED


def test_exact_profile_only_activates_named_boundaries(monkeypatch):
    monkeypatch.setenv(PROFILE_ENV, PROFILE_VALUE)
    caps, providers = registry()
    state = register_it_glue_write_foundation(
        capabilities=caps, providers=providers, now=datetime.now(timezone.utc))
    assert state.enabled is True
    assert set(state.capability_names) == set(BASE_CANONICAL_CAPABILITIES)
    for name in CANONICAL_CAPABILITIES:
        expected = CapabilityLifecycle.ACTIVE if name in BASE_CANONICAL_CAPABILITIES else CapabilityLifecycle.BUILDING
        assert caps.get(capability_name=name, version="1.0").lifecycle_status is expected
    assert providers.get(PROVIDER_ID).lifecycle_status is ProviderLifecycle.AVAILABLE


def test_unknown_profile_fails_closed(monkeypatch):
    monkeypatch.setenv(PROFILE_ENV, "anything-else")
    caps, providers = registry()
    with pytest.raises(ItGlueWriteActivationError, match="PROFILE"):
        register_it_glue_write_foundation(
            capabilities=caps, providers=providers, now=datetime.now(timezone.utc))


def test_trusted_mapping_is_reverse_verified_and_not_supplied_by_caller():
    bindings, boundaries = Bindings(), Boundaries()
    authority = ValidatedClientItGlueWriteAuthority(bindings, boundaries)
    authority.require_authorized(context())
    assert authority.organization_id_for_client(client_id="client-aot-internal") == 81
    boundaries.reverse_client = "other-client"
    with pytest.raises(ConnectorAuthorizationError, match="CONFLICT"):
        authority.organization_id_for_client(client_id="client-aot-internal")


@pytest.mark.parametrize("change,code", [
    ({"status": BoundaryStatus.PENDING}, "VALIDATED_CLIENT"),
    ({"validated": False}, "VALIDATED_CLIENT"),
    ({"org": "bad"}, "VALIDATED_CLIENT"),
    ({"reverse_id": "other-binding"}, "CONFLICT"),
    ({"reverse_client": "other-client"}, "CONFLICT"),
    ({"client": "other-client"}, "VALIDATED_CLIENT"),
])
def test_invalid_boundaries_rejected(change, code):
    boundaries = Boundaries()
    for key, value in change.items():
        setattr(boundaries, key, value)
    authority = ValidatedClientItGlueWriteAuthority(Bindings(), boundaries)
    with pytest.raises(ConnectorAuthorizationError, match=code):
        authority.require_authorized(context())


@pytest.mark.parametrize("principal", ["unbound", "jason-autonomy-worker"])
def test_non_human_or_unbound_principal_rejected(principal):
    authority = ValidatedClientItGlueWriteAuthority(Bindings(), Boundaries())
    with pytest.raises(ConnectorAuthorizationError):
        authority.require_authorized(context(principal=principal))


def test_disabled_invoker_builder_cannot_expose_write(monkeypatch):
    monkeypatch.delenv(PROFILE_ENV, raising=False)
    with pytest.raises(ItGlueWriteActivationError, match="DISABLED"):
        build_it_glue_write_invoker(
            openbao_url="http://openbao:8200", transport=object(),
            audit=object(), bindings=Bindings(), boundaries=Boundaries())


def test_unprovisioned_write_approle_does_not_fallback_to_read(monkeypatch, tmp_path):
    monkeypatch.setenv(PROFILE_ENV, PROFILE_VALUE)
    with pytest.raises(ItGlueWriteActivationError, match="UNPROVISIONED"):
        build_it_glue_write_invoker(
            openbao_url="http://openbao:8200", transport=object(),
            audit=object(), bindings=Bindings(), boundaries=Boundaries(),
            role_id_path=tmp_path / "write-role-absent",
            secret_id_path=tmp_path / "write-secret-absent",
        )


def test_explicit_write_separate_secret_factory_and_scoped_canonical_map(monkeypatch, tmp_path):
    monkeypatch.setenv(PROFILE_ENV, PROFILE_VALUE)
    role = tmp_path / "role"
    secret = tmp_path / "secret"
    role.write_text("fake-role")
    secret.write_text("fake-secret")
    delegate = build_it_glue_write_invoker(
        openbao_url="http://openbao:8200", transport=object(), audit=object(),
        bindings=Bindings(), boundaries=Boundaries(),
        role_id_path=role, secret_id_path=secret, claims_path=tmp_path / "claims.db",
    )
    assert set(delegate.provider_capability_map.values()) == {
        CANONICAL_CAPABILITIES[name] for name in BASE_CANONICAL_CAPABILITIES}
    assert set(delegate.connectors) == {PROVIDER_ID}
    connector = delegate.connectors[PROVIDER_ID]
    assert set(connector.capabilities) == set(CANONICAL_CAPABILITIES.values())
    assert str(connector.credentials.role_id_path) == str(role)
    assert str(connector.credentials.secret_id_path) == str(secret)
    from connectors.core.openbao_secrets import (
        IT_GLUE_WRITE_SHARED_MAPPINGS, IT_GLUE_WRITE_SHARED_FIELDS,
        OpenBaoSecretResolutionError,
    )
    assert connector.credentials._mappings == IT_GLUE_WRITE_SHARED_MAPPINGS
    assert connector.credentials._allowed_fields == IT_GLUE_WRITE_SHARED_FIELDS
    with pytest.raises(OpenBaoSecretResolutionError,match="not configured"):
        connector.credentials.resolve("it_glue.readonly",context())


def test_all_canonical_operations_are_explicit_approved_names():
    assert LEGACY_CANONICAL_CAPABILITIES == {
        "documentation.flexible.asset.create": "it_glue.flexible_asset.create",
        "documentation.flexible.asset.update": "it_glue.flexible_asset.update",
        "documentation.document.create": "it_glue.document.create",
        "documentation.document.update": "it_glue.document.update",
        "documentation.document.section.create": "it_glue.document.section.create",
        "documentation.document.section.update": "it_glue.document.section.update",
        "documentation.document.image.create": "it_glue.document.image.create",
        "documentation.attachment.create": "it_glue.attachment.create",
        "documentation.attachment.update": "it_glue.attachment.update",
        "documentation.configuration.create": "it_glue.configuration.create",
        "documentation.configuration.update": "it_glue.configuration.update",
    }



def test_separate_content_profile_requires_new_explicit_trust(monkeypatch):
    monkeypatch.setenv(PROFILE_ENV, CONTENT_PROFILE_VALUE)
    caps, providers = registry()
    state = register_it_glue_write_foundation(
        capabilities=caps, providers=providers, now=datetime.now(timezone.utc))
    assert state.enabled and state.profile == CONTENT_PROFILE_VALUE
    assert set(state.capability_names) == set(CONTENT_CANONICAL_CAPABILITIES)
    for name in CANONICAL_CAPABILITIES:
        expected = (CapabilityLifecycle.ACTIVE if name in CONTENT_CANONICAL_CAPABILITIES
                    else CapabilityLifecycle.BUILDING)
        assert caps.get(capability_name=name, version="1.0").lifecycle_status is expected


def test_attachment_profile_v3_explicitly_registers_all_capabilities(monkeypatch):
    monkeypatch.setenv(PROFILE_ENV, ATTACHMENT_PROFILE_VALUE)
    caps, providers = registry()
    state = register_it_glue_write_foundation(
        capabilities=caps, providers=providers, now=datetime.now(timezone.utc))
    assert state.enabled and state.profile == ATTACHMENT_PROFILE_VALUE
    assert set(state.capability_names) == set(ATTACHMENT_CANONICAL_CAPABILITIES)
    for name in CANONICAL_CAPABILITIES:
        expected = (CapabilityLifecycle.ACTIVE if name in ATTACHMENT_CANONICAL_CAPABILITIES
                    else CapabilityLifecycle.BUILDING)
        assert caps.get(capability_name=name, version="1.0").lifecycle_status is expected


def test_configuration_notes_v4_requires_separate_explicit_profile(monkeypatch):
    monkeypatch.setenv(PROFILE_ENV, NOTES_PROFILE_VALUE)
    caps, providers = registry()
    state = register_it_glue_write_foundation(
        capabilities=caps, providers=providers, now=datetime.now(timezone.utc))
    assert state.enabled and state.profile == NOTES_PROFILE_VALUE
    assert set(state.capability_names) == set(NOTES_CANONICAL_CAPABILITIES)
    assert all(caps.get(capability_name=name, version="1.0").lifecycle_status
               is CapabilityLifecycle.ACTIVE for name in NOTES_CANONICAL_CAPABILITIES)
    assert all(caps.get(capability_name=name, version="1.0").lifecycle_status
               is CapabilityLifecycle.BUILDING for name in CRUD_CANONICAL_CAPABILITIES)


def test_crud_profile_adds_exact_delete_and_schema_capabilities(monkeypatch):
    from kernel.capabilities import CapabilityRisk
    monkeypatch.setenv(PROFILE_ENV, CRUD_PROFILE_VALUE)
    caps, providers = registry()
    state = register_it_glue_write_foundation(
        capabilities=caps, providers=providers, now=datetime.now(timezone.utc))
    assert set(state.capability_names) == set(CANONICAL_CAPABILITIES)
    assert len(state.capability_names) == 19
    assert CRUD_CANONICAL_CAPABILITIES == {
        "documentation.document.delete": "it_glue.document.delete",
        "documentation.flexible.asset.delete": "it_glue.flexible_asset.delete",
        **{"documentation.flexible.asset." + family + "." + verb:
           "it_glue.flexible_asset." + family + "." + verb
           for family in ("type", "field") for verb in ("create", "update", "delete")},
    }
    for name in state.capability_names:
        cap = caps.get(capability_name=name, version="1.0")
        assert cap.approval.required and cap.approval.approver_classes == ("owner",)
        assert cap.metadata["operation"] == name.rsplit(".", 1)[1]
        assert cap.maximum_attempts == 1 and cap.idempotency_key_required
        assert cap.risk_level is (CapabilityRisk.HIGH if name in CRUD_CANONICAL_CAPABILITIES
                                  else CapabilityRisk.MEDIUM)


def test_schema_scope_requires_current_unscoped_human_binding(monkeypatch):
    from dataclasses import replace
    binding = SimpleNamespace(client_id=None, status="active", jason_identity_id="technician",
        microsoft_tenant_id="verified-tenant", microsoft_object_id="verified-object")
    bindings = SimpleNamespace(find_active_by_jason_identity=lambda **_: binding)
    authority = ValidatedClientItGlueWriteAuthority(bindings, Boundaries())
    scoped = replace(context(client=None), capability="it_glue.flexible_asset.type.create")
    authority.require_schema_authorized(scoped)
    for key, bad in (("client_id", "client-aot-internal"), ("status", "inactive"),
                     ("microsoft_tenant_id", None), ("jason_identity_id", "other")):
        prior = getattr(binding, key)
        setattr(binding, key, bad)
        with pytest.raises(ConnectorAuthorizationError, match="ACCOUNT_SCHEMA_AUTHORITY"):
            authority.require_schema_authorized(scoped)
        setattr(binding, key, prior)
    for changed in (replace(scoped, client_id="client-aot-internal"),
                    replace(scoped, requester_kind="service"),
                    replace(scoped, mode="observe"),
                    replace(scoped, capability="it_glue.document.update")):
        with pytest.raises(ConnectorAuthorizationError, match="ACCOUNT_SCHEMA_AUTHORITY"):
            authority.require_schema_authorized(changed)


def test_builder_connects_exact_existing_msa_gate_without_generic_write_permission(monkeypatch, tmp_path):
    monkeypatch.setenv(PROFILE_ENV, PROFILE_VALUE)
    role, secret = tmp_path / "role", tmp_path / "secret"
    role.write_text("fake-role")
    secret.write_text("fake-secret")
    gate = MsaVerifier(True)
    delegate = build_it_glue_write_invoker(
        openbao_url="http://openbao:8200", transport=object(), audit=object(),
        bindings=Bindings(), boundaries=Boundaries(), msa_verifier=gate,
        role_id_path=role, secret_id_path=secret,
        claims_path=tmp_path / "claims.sqlite3",
    )
    authority = delegate.connectors[PROVIDER_ID].authorization
    assert authority.msa_verifier is gate
    authority.require_authorized(context())
    assert gate.calls == []  # Internal AOT exception is still separately scoped.
    b = authority.boundaries
    b.client = b.reverse_client = "101"
    authority.require_authorized(context(client="101"))
    assert gate.calls == [("101", 81)]


def test_msa_provider_verification_exception_fails_closed():
    class Unavailable:
        def verified_msa_client(self, *, client_id, itglue_org_id):
            raise RuntimeError("provider failed")

    b = Boundaries()
    b.client = b.reverse_client = "101"
    authority = ValidatedClientItGlueWriteAuthority(Bindings(), b, Unavailable())
    with pytest.raises(ConnectorAuthorizationError, match="ACTIVE_MSA_AND_PSA_LINK_REQUIRED"):
        authority.require_authorized(context(client="101"))


def test_writer_msa_gate_remains_source_off_and_binds_no_new_credentials(monkeypatch):
    monkeypatch.delenv(MSA_GATE_PROFILE_ENV, raising=False)
    assert current_msa_write_gate_from_environment(
        openbao_url="http://openbao:8200", transport=object(),
        audit=object(), boundaries=Boundaries()) is None


@pytest.mark.parametrize("profile", ["enabled", "MSA", "off", "unbounded"])
def test_writer_msa_gate_invalid_profiles_fail_closed(monkeypatch, profile):
    monkeypatch.setenv(MSA_GATE_PROFILE_ENV, profile)
    with pytest.raises(ItGlueWriteActivationError, match="GATE_PROFILE_INVALID"):
        current_msa_write_gate_from_environment(
            openbao_url="http://openbao:8200", transport=object(),
            audit=object(), boundaries=Boundaries())


def test_writer_msa_gate_incomplete_required_config_denied(monkeypatch):
    monkeypatch.setenv(MSA_GATE_PROFILE_ENV, MSA_GATE_PROFILE)
    monkeypatch.delenv(MSA_POLICY_PATH_ENV, raising=False)
    monkeypatch.delenv(MSA_READER_ID_ENV, raising=False)
    with pytest.raises(ItGlueWriteActivationError, match="EXACT_CONFIG_REQUIRED"):
        current_msa_write_gate_from_environment(
            openbao_url="http://openbao:8200", transport=object(),
            audit=object(), boundaries=Boundaries())


def test_writer_msa_gate_no_shared_or_unprovisioned_read_approle(monkeypatch, tmp_path):
    role = tmp_path / "one-role"
    secret = tmp_path / "one-secret"
    role.write_text("synthetic")
    secret.write_text("synthetic")
    policy = tmp_path / "source-policy.json"
    policy.write_text('{"schema_version":"1.0","mapping_profile":"manual-msa-reviewed-v1",'
                      '"default_write_enabled":false,"eligible_contract_policy":{}}')
    with pytest.raises(ItGlueWriteActivationError, match="SEPARATE_READ_APPROLE_REQUIRED"):
        build_current_it_glue_msa_verifier(
            openbao_url="http://openbao:8200", transport=object(), audit=object(),
            boundaries=Boundaries(), policy_path=policy, reader_identity="admin",
            autotask_role=role, autotask_secret=secret,
            itglue_role=role, itglue_secret=secret,
        )


def test_writer_msa_gate_missing_policy_does_not_fallback_to_allow(tmp_path):
    role_paths = [tmp_path / f"role-{i}" for i in range(4)]
    for file in role_paths:
        file.write_text("synthetic")
    with pytest.raises(ItGlueWriteActivationError, match="APPROVED_POLICY_REQUIRED"):
        build_current_it_glue_msa_verifier(
            openbao_url="http://openbao:8200", transport=object(), audit=object(),
            boundaries=Boundaries(), policy_path=tmp_path / "absent-policy.json",
            reader_identity="owner-bound-read",
            autotask_role=role_paths[0], autotask_secret=role_paths[1],
            itglue_role=role_paths[2], itglue_secret=role_paths[3],
        )
