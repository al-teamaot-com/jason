from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from kernel.capabilities import CapabilityRegistryService, InMemoryCapabilityRegistry
from kernel.execution_providers import ExecutionProviderRegistryService, InMemoryExecutionProviderRegistry
from kernel.execution_providers import ProviderApproval, ProviderHealth, ProviderLifecycle
from connectors.autotask.capability_manifest import build_autotask_manifest
from orchestrator.open_world_discovery import OpenWorldResourceDiscovery
from orchestrator.open_world_schema import OpenWorldSchemaError
from orchestrator.provider_read_capability_catalog import register_provider_read_foundation
from orchestrator.resource_capability_catalog import DATTO_RMM_PROVIDER, register_endpoint_resource_foundation


class Items:
    def __init__(self, items):
        self.items = items

    def list_all(self):
        return tuple(self.items)


def fixtures():
    caps = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    providers = ExecutionProviderRegistryService(registry=InMemoryExecutionProviderRegistry())
    register_endpoint_resource_foundation(capabilities=caps, providers=providers, now=datetime.now(timezone.utc))
    capability = caps.get_current(capability_name="endpoint.device.search", allow_pilot=True)
    return capability, providers.get(DATTO_RMM_PROVIDER)


def test_discovers_unfamiliar_registered_resources_from_multiple_providers():
    capability, provider = fixtures()
    capability = replace(capability, capability_name="example.widget.search", metadata={
        **capability.metadata, "resource_types": "example_widget", "operation": "search",
        "selector_required": "false", "selector_keys": "name",
        "selector_source_policy": {},
    })
    providers = [replace(provider, provider_id=name, capabilities=frozenset({capability.capability_name}))
                 for name in ("provider-a", "provider-b")]
    catalog = OpenWorldResourceDiscovery(capabilities=Items([capability]), providers=Items(providers)).discover()
    assert {r.provider_id for r in catalog.resources} == {"provider-a", "provider-b"}
    assert all(r.resource_type == "example_widget" and r.collection_supported for r in catalog.resources)
    assert len({r.resource_handle for r in catalog.resources}) == 2


@pytest.mark.parametrize("required", ["", "unknown", "0", None, "TRUE"])
def test_unknown_selector_requirement_never_grants_collection_access(required):
    capability, provider = fixtures()
    capability = replace(capability, metadata={**capability.metadata, "selector_required": required})
    catalog = OpenWorldResourceDiscovery(capabilities=Items([capability]), providers=Items([provider])).discover()
    assert not any(resource.collection_supported for resource in catalog.resources)


@pytest.mark.parametrize("policy", ["invalid", {"not_a_selector": "verified_entity_only"}, {"name": "unrecognized"}])
def test_invalid_selector_policy_does_not_become_an_unrestricted_read(policy):
    capability, provider = fixtures()
    capability = replace(capability, metadata={**capability.metadata, "selector_source_policy": policy})
    with pytest.raises(OpenWorldSchemaError, match="no governed open-world resources"):
        OpenWorldResourceDiscovery(capabilities=Items([capability]), providers=Items([provider])).discover()


@pytest.mark.parametrize("override", [
    {"read_only": "false"}, {"provider_neutral": "false"}, {"operation": "execute"},
])
def test_mutations_and_non_neutral_capabilities_are_not_discovered(override):
    capability, provider = fixtures()
    capability = replace(capability, metadata={**capability.metadata, **override})
    with pytest.raises(OpenWorldSchemaError):
        OpenWorldResourceDiscovery(capabilities=Items([capability]), providers=Items([provider])).discover()


def test_existing_broker_supplies_missing_collection_and_identity_contracts():
    caps = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    providers = ExecutionProviderRegistryService(registry=InMemoryExecutionProviderRegistry())
    register_provider_read_foundation(capabilities=caps, providers=providers, now=datetime.now(timezone.utc))
    provider = replace(providers.get("autotask"), lifecycle_status=ProviderLifecycle.AVAILABLE,
                       approval_status=ProviderApproval.APPROVED, health_status=ProviderHealth.HEALTHY)
    manifest = build_autotask_manifest()
    broker = SimpleNamespace(list_integrations=lambda: (SimpleNamespace(
        operational=True, provider_id=provider.provider_id, resources=manifest.resources),))
    discovery = OpenWorldResourceDiscovery(capabilities=caps, providers=Items([provider]), broker=broker)
    resources = discovery.discover().resources
    search = next(r for r in resources if r.capability_name == "service.company.search" and r.resource_type == "service_company")
    exact = next(r for r in resources if r.capability_name == "service.company.read" and r.resource_type == "service_company")
    assert search.collection_supported
    assert not exact.collection_supported
    assert dict(exact.selector_source_policy)["resource_id"] == "verified_entity_only"
    aliases = [r for r in resources if r.capability_name == "service.company.read"]
    assert all(dict(r.selector_source_policy)["resource_id"] == "verified_entity_only" for r in aliases)

    # An explicit capability restriction wins over broker collection metadata.
    cap = caps.get_current(capability_name="service.company.search", allow_pilot=True)
    restricted = replace(cap, metadata={**cap.metadata, "selector_required": "true"})
    limited = OpenWorldResourceDiscovery(capabilities=Items([restricted]), providers=Items([provider]), broker=broker).discover()
    assert not any(r.collection_supported for r in limited.resources)


def test_broker_contract_does_not_cross_provider_boundaries():
    capability, provider = fixtures()
    capability = replace(capability, metadata={k: v for k, v in capability.metadata.items() if k != "selector_required"})
    operation = SimpleNamespace(read_only=True, capability_name=capability.capability_name,
                                kind=SimpleNamespace(value="search"), collection_supported=True, selector_names=())
    resource = SimpleNamespace(resource_type="endpoint", operations=(operation,), selectors=())
    broker = SimpleNamespace(list_integrations=lambda: (SimpleNamespace(operational=True, provider_id="other", resources=(resource,)),))
    discovered = OpenWorldResourceDiscovery(capabilities=Items([capability]), providers=Items([provider]), broker=broker).discover()
    assert not any(r.collection_supported for r in discovered.resources)


def test_inactive_broker_does_not_authorize_collection_reads():
    capability, provider = fixtures()
    capability = replace(capability, metadata={k: v for k, v in capability.metadata.items() if k != "selector_required"})
    operation = SimpleNamespace(read_only=True, capability_name=capability.capability_name,
                                kind=SimpleNamespace(value="search"), collection_supported=True, selector_names=())
    resource = SimpleNamespace(resource_type="endpoint", operations=(operation,), selectors=())
    broker = SimpleNamespace(list_integrations=lambda: (SimpleNamespace(operational=False, provider_id=provider.provider_id, resources=(resource,)),))
    discovered = OpenWorldResourceDiscovery(capabilities=Items([capability]), providers=Items([provider]), broker=broker).discover()
    assert not any(r.collection_supported for r in discovered.resources)


def test_unavailable_provider_is_not_discovered():
    capability, provider = fixtures()
    provider = replace(provider, health_status=ProviderHealth.UNAVAILABLE)
    with pytest.raises(OpenWorldSchemaError):
        OpenWorldResourceDiscovery(capabilities=Items([capability]), providers=Items([provider])).discover()
