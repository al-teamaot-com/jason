"""The existing broker describes governed IT Glue actions without granting writes."""
from datetime import datetime, timezone

import pytest

from kernel.capabilities import CapabilityRegistryService, InMemoryCapabilityRegistry
from kernel.execution_providers import ExecutionProviderRegistryService, InMemoryExecutionProviderRegistry
from orchestrator.integration_broker import IntegrationBroker, broker_model_context
from jason_runtime.it_glue_record_management import (
    CANONICAL_CAPABILITIES, CRUD_PROFILE_VALUE, PROFILE_ENV, PROFILE_VALUE,
    ItGlueWriteActivationError, build_it_glue_write_operation_manifest,
    register_it_glue_write_foundation,
)


def _registry(monkeypatch, profile):
    if profile:
        monkeypatch.setenv(PROFILE_ENV, profile)
    else:
        monkeypatch.delenv(PROFILE_ENV, raising=False)
    capabilities = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    providers = ExecutionProviderRegistryService(registry=InMemoryExecutionProviderRegistry())
    activation = register_it_glue_write_foundation(
        capabilities=capabilities, providers=providers,
        now=datetime(2026, 12, 10, tzinfo=timezone.utc),
    )
    broker = IntegrationBroker(capabilities=capabilities, providers=providers)
    return capabilities, activation, broker


def test_no_write_discovery_when_disabled(monkeypatch):
    capabilities, activation, broker = _registry(monkeypatch, None)
    assert not activation.enabled
    with pytest.raises(ItGlueWriteActivationError, match="REQUIRES_ACTIVATION"):
        build_it_glue_write_operation_manifest(capabilities=capabilities, activation=activation)
    assert broker.list_integrations() == ()


def test_dynamic_catalog_is_bounded_by_activated_governed_registry(monkeypatch):
    capabilities, activation, broker = _registry(monkeypatch, CRUD_PROFILE_VALUE)
    manifest = build_it_glue_write_operation_manifest(
        capabilities=capabilities, activation=activation,
    )
    broker.register(manifest)
    assert manifest.provider_id == "it_glue_record_management"
    assert {operation.capability_name for resource in manifest.resources
            for operation in resource.operations} == set(CANONICAL_CAPABILITIES)
    assert all(not operation.read_only for resource in manifest.resources
               for operation in resource.operations)
    view = broker.get(manifest.integration_id)
    assert view.operational
    model = broker_model_context(broker)
    assert len(model['resources']) == len(manifest.resources)
    assert any(operation['kind'] == 'create'
               for resource in model['resources'] for operation in resource['operations'])
    assert any(operation['kind'] == 'delete'
               for resource in model['resources'] for operation in resource['operations'])
    from orchestrator.investigation_decision import _eligible_operation_targets
    assert not _eligible_operation_targets(broker=broker, context=None)


def test_legacy_profile_does_not_expose_new_crud(monkeypatch):
    capabilities, activation, broker = _registry(monkeypatch, PROFILE_VALUE)
    manifest = build_it_glue_write_operation_manifest(
        capabilities=capabilities, activation=activation,
    )
    broker.register(manifest)
    names = {op.capability_name for item in manifest.resources for op in item.operations}
    assert names == set(activation.capability_names)
    assert not any(name.endswith('.delete') for name in names)
    assert not any('.flexible.asset.type.' in name for name in names)
