import json
from datetime import datetime, timezone
from dataclasses import replace
from types import SimpleNamespace

import pytest

from connectors.autotask.capability_manifest import build_autotask_manifest
from connectors.datto_rmm.capability_manifest import build_datto_rmm_manifest
from connectors.datto_rmm.connector import DattoRmmConnector
from kernel.capabilities import CapabilityRegistryService, InMemoryCapabilityRegistry
from kernel.execution_providers import (
    ExecutionProviderRegistryService, InMemoryExecutionProviderRegistry,
    ProviderApproval, ProviderHealth, ProviderLifecycle,
)
from orchestrator.open_world_discovery import OpenWorldResourceDiscovery
from orchestrator.governed_schema_probe import GovernedSchemaProbe
from orchestrator.open_world_enrichment import OpenWorldCatalogEnricher
from orchestrator.open_world_evidence_materialization import OpenWorldEvidenceMaterializer
from orchestrator.open_world_execution import OpenWorldExecutionCoordinator, OpenWorldExecutionError
from orchestrator.provider_read_argument_adapter import adapt_autotask_arguments
from orchestrator.provider_read_capability_catalog import SERVICE_SERVICE_BUNDLE_SEARCH, register_provider_read_foundation
from orchestrator.resource_capability_catalog import MANAGEMENT_SITE_SEARCH, register_endpoint_resource_foundation

from orchestrator.dynamic_conversation_intent import (
    GroundedConversationIntentBuilder,
)
from orchestrator.dynamic_conversation_kernel import (
    ConversationEntity,
    DynamicConversationContext,
)
from orchestrator.governed_query import (
    DeterministicGovernedQueryEngine, GovernedQueryPlan, QueryField, QueryLiteral, QueryPredicate, QueryProjection,
)
from orchestrator.open_world_query_planning import (
    OpenWorldQueryPlan, OpenWorldQueryPlanner,
    OpenWorldQuerySource,
)
from orchestrator.open_world_schema import (
    DiscoveredField,
    DiscoveredResourceSchema,
    OpenWorldResourceCatalog, OpenWorldSchemaError,
)
from orchestrator.open_world_selector_grounding import (
    OpenWorldGroundedSelectorResolver, OpenWorldSelectorGroundingError,
)


class BindingClient:
    def __init__(self, proposal):
        self.proposal = proposal
        self.calls = []

    def complete(
        self,
        *,
        system,
        user,
        schema,
        max_output_tokens,
    ):
        self.calls.append(
            {
                "system": system,
                "user": user,
                "schema": schema,
                "max_output_tokens": (
                    max_output_tokens
                ),
            }
        )
        return self.proposal


def resource(
    *,
    resource_type="thing",
    collection_supported=False,
    selector_keys=None,
):
    effective_selector_keys = (
        tuple(selector_keys)
        if selector_keys is not None
        else (
            ("name",)
            if not collection_supported
            else ()
        )
    )

    return DiscoveredResourceSchema(
        provider_id="provider-a",
        capability_name="thing.search",
        resource_type=resource_type,
        operation="search",
        collection_supported=(
            collection_supported
        ),
        selector_keys=(
            effective_selector_keys
        ),
        fields=(
            DiscoveredField(
                name="value",
                path="branch.value",
                value_type="string",
            ),
        ),
    )


def context():
    return DynamicConversationContext(
        conversation_id="conv-1",
        principal_id="person-1",
        organization_id="org-1",
    )


def test_exact_literal_makes_selector_only_resource_eligible():
    item = resource()

    client = BindingClient(
        {
            "bindings": [
                {
                    "argument": "name",
                    "source_type": "literal",
                    "source_id": None,
                    "literal": "NODE-77",
                }
            ]
        }
    )

    resolver = OpenWorldGroundedSelectorResolver(
        builder=GroundedConversationIntentBuilder(
            client=client
        )
    )

    result = resolver.ground(
        human_text=(
            "Show the current value for NODE-77"
        ),
        context=context(),
        catalog=OpenWorldResourceCatalog(
            resources=(
                item,
            )
        ),
    )

    assert (
        result.catalog.resources
        == (
            item,
        )
    )

    assert (
        result.selectors_by_handle[
            item.resource_handle
        ]
        == "NODE-77"
    )


def test_ungrounded_selector_only_resource_is_not_eligible():
    selector_only = resource()

    collection = resource(
        resource_type="collection-thing",
        collection_supported=True,
    )

    client = BindingClient(
        {
            "bindings": [],
        }
    )

    resolver = OpenWorldGroundedSelectorResolver(
        builder=GroundedConversationIntentBuilder(
            client=client
        )
    )

    result = resolver.ground(
        human_text=(
            "Show all available information"
        ),
        context=context(),
        catalog=OpenWorldResourceCatalog(
            resources=(
                selector_only,
                collection,
            )
        ),
    )

    assert result.catalog.resources == (
        collection,
    )

    assert (
        selector_only.resource_handle
        not in result.selectors_by_handle
    )


def test_active_verified_entity_can_ground_selector():
    item = resource()

    verified = ConversationEntity(
        ref="entity-1",
        kind="thing",
        canonical_id="durable-77",
        display_name="NODE-77",
        provenance="verified evidence",
    )

    verified_context = DynamicConversationContext(
        conversation_id="conv-1",
        principal_id="person-1",
        organization_id="org-1",
        entities=(
            verified,
        ),
        active_entity_refs={
            "thing": "entity-1",
        },
    )

    client = BindingClient(
        {
            "bindings": [
                {
                    "argument": "name",
                    "source_type": "entity",
                    "source_id": (
                        "entity-1:display_name"
                    ),
                    "literal": None,
                }
            ]
        }
    )

    resolver = OpenWorldGroundedSelectorResolver(
        builder=GroundedConversationIntentBuilder(
            client=client
        )
    )

    result = resolver.ground(
        human_text=(
            "What about that resource?"
        ),
        context=verified_context,
        catalog=OpenWorldResourceCatalog(
            resources=(
                item,
            )
        ),
    )

    assert (
        result.selectors_by_handle[
            item.resource_handle
        ]
        == "NODE-77"
    )


def test_collection_resource_accepts_safe_optional_grounded_selector():
    item = resource(
        collection_supported=True,
        selector_keys=(
            "name",
            "resource_id",
        ),
    )

    client = BindingClient(
        {
            "bindings": [
                {
                    "argument": "name",
                    "source_type": "literal",
                    "source_id": None,
                    "literal": "50282",
                }
            ]
        }
    )

    resolver = OpenWorldGroundedSelectorResolver(
        builder=GroundedConversationIntentBuilder(
            client=client
        )
    )

    grounded = resolver.ground(
        human_text=(
            "do we have a device 50282"
        ),
        context=context(),
        catalog=OpenWorldResourceCatalog(
            resources=(
                item,
            )
        ),
    )

    assert grounded.catalog.resources == (
        item,
    )

    assert (
        grounded.selectors_by_handle[
            item.resource_handle
        ]
        == "50282"
    )


def test_collection_resource_remains_eligible_without_grounded_selector():
    item = resource(
        collection_supported=True,
        selector_keys=(
            "name",
            "resource_id",
        ),
    )

    client = BindingClient(
        {
            "bindings": [],
        }
    )

    resolver = OpenWorldGroundedSelectorResolver(
        builder=GroundedConversationIntentBuilder(
            client=client
        )
    )

    grounded = resolver.ground(
        human_text=(
            "list the managed devices"
        ),
        context=context(),
        catalog=OpenWorldResourceCatalog(
            resources=(
                item,
            )
        ),
    )

    assert grounded.catalog.resources == (
        item,
    )

    assert (
        item.resource_handle
        not in grounded.selectors_by_handle
    )


def test_bind_plan_forwards_optional_selector_to_collection_source():
    item = resource(
        collection_supported=True,
        selector_keys=(
            "name",
            "resource_id",
        ),
    )

    source = OpenWorldQuerySource(
        alias="r",
        resource_handle=(
            item.resource_handle
        ),
        field_paths=(
            "branch.value",
        ),
        selector_reference=None,
    )

    plan = OpenWorldQueryPlan(
        sources=(
            source,
        ),
        relational_plan=GovernedQueryPlan(
            sources=(
                "r",
            ),
        ),
        answer_mode="scalar",
    )

    resolver = OpenWorldGroundedSelectorResolver(
        builder=GroundedConversationIntentBuilder(
            client=BindingClient(
                {
                    "bindings": [],
                }
            )
        )
    )

    bound = resolver.bind_plan(
        plan=plan,
        catalog=OpenWorldResourceCatalog(
            resources=(
                item,
            )
        ),
        selectors_by_handle={
            item.resource_handle: "50282",
        },
    )

    assert (
        bound.sources[0].selector_reference
        == "50282"
    )


def test_selector_only_resource_still_requires_grounded_selector():
    item = resource(
        collection_supported=False,
        selector_keys=(
            "name",
        ),
    )

    source = OpenWorldQuerySource(
        alias="r",
        resource_handle=(
            item.resource_handle
        ),
        field_paths=(
            "branch.value",
        ),
        selector_reference=None,
    )

    plan = OpenWorldQueryPlan(
        sources=(
            source,
        ),
        relational_plan=GovernedQueryPlan(
            sources=(
                "r",
            ),
        ),
        answer_mode="scalar",
    )

    resolver = OpenWorldGroundedSelectorResolver(
        builder=GroundedConversationIntentBuilder(
            client=BindingClient(
                {
                    "bindings": [],
                }
            )
        )
    )

    try:
        resolver.bind_plan(
            plan=plan,
            catalog=OpenWorldResourceCatalog(
                resources=(
                    item,
                )
            ),
            selectors_by_handle={},
        )
    except Exception as error:
        assert (
            "has no grounded selector"
            in str(error)
        )
    else:
        raise AssertionError(
            "selector-only resource must fail closed "
            "without a grounded selector"
        )


def test_rejected_selector_candidate_does_not_abort_other_eligible_resource():
    collection = resource(
        resource_type="thing-collection",
        collection_supported=True,
        selector_keys=(
            "name",
        ),
    )

    verified_only = DiscoveredResourceSchema(
        provider_id="provider-a",
        capability_name="thing.read",
        resource_type="thing",
        operation="read",
        collection_supported=False,
        selector_keys=(
            "resource_id",
        ),
        fields=(
            DiscoveredField(
                name="value",
                path="branch.value",
                value_type="string",
            ),
        ),
        selector_source_policy=(
            (
                "resource_id",
                "verified_entity_only",
            ),
        ),
    )

    class SequencedClient:
        def __init__(self):
            self.calls = 0

        def complete(
            self,
            *,
            system,
            user,
            schema,
            max_output_tokens,
        ):
            self.calls += 1

            if self.calls == 1:
                return {
                    "bindings": [
                        {
                            "argument": "name",
                            "source_type": "literal",
                            "source_id": None,
                            "literal": "NODE-77",
                        }
                    ]
                }

            return {
                "bindings": [
                    {
                        "argument": "resource_id",
                        "source_type": "literal",
                        "source_id": None,
                        "literal": "NODE-77",
                    }
                ]
            }

    resolver = OpenWorldGroundedSelectorResolver(
        builder=GroundedConversationIntentBuilder(
            client=SequencedClient()
        )
    )

    grounded = resolver.ground(
        human_text="Find NODE-77",
        context=context(),
        catalog=OpenWorldResourceCatalog(
            resources=(
                collection,
                verified_only,
            )
        ),
    )

    assert collection in grounded.catalog.resources
    assert verified_only not in grounded.catalog.resources

    assert (
        grounded.selectors_by_handle[
            collection.resource_handle
        ]
        == "NODE-77"
    )


def test_rejected_only_candidate_still_fails_closed():
    verified_only = DiscoveredResourceSchema(
        provider_id="provider-a",
        capability_name="thing.read",
        resource_type="thing",
        operation="read",
        collection_supported=False,
        selector_keys=(
            "resource_id",
        ),
        fields=(
            DiscoveredField(
                name="value",
                path="branch.value",
                value_type="string",
            ),
        ),
        selector_source_policy=(
            (
                "resource_id",
                "verified_entity_only",
            ),
        ),
    )

    client = BindingClient(
        {
            "bindings": [
                {
                    "argument": "resource_id",
                    "source_type": "literal",
                    "source_id": None,
                    "literal": "NODE-77",
                }
            ]
        }
    )

    resolver = OpenWorldGroundedSelectorResolver(
        builder=GroundedConversationIntentBuilder(
            client=client
        )
    )

    try:
        resolver.ground(
            human_text="Read NODE-77",
            context=context(),
            catalog=OpenWorldResourceCatalog(
                resources=(
                    verified_only,
                )
            ),
        )
    except Exception as error:
        assert (
            "no executable governed resources"
            in str(error)
        )
    else:
        raise AssertionError(
            "a rejected sole candidate must fail closed"
        )


def search_resources(capability):
    caps = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    providers = ExecutionProviderRegistryService(registry=InMemoryExecutionProviderRegistry())
    site = capability == MANAGEMENT_SITE_SEARCH
    register = register_endpoint_resource_foundation if site else register_provider_read_foundation
    register(capabilities=caps, providers=providers, now=datetime.now(timezone.utc))
    manifest = build_datto_rmm_manifest() if site else build_autotask_manifest()
    provider = replace(providers.get(manifest.provider_id), lifecycle_status=ProviderLifecycle.AVAILABLE,
                       approval_status=ProviderApproval.APPROVED, health_status=ProviderHealth.HEALTHY)
    broker = SimpleNamespace(list_integrations=lambda: (SimpleNamespace(
        operational=True, provider_id=provider.provider_id, resources=manifest.resources),))
    catalog = OpenWorldResourceDiscovery(
        capabilities=caps, providers=SimpleNamespace(list_all=lambda: (provider,)), broker=broker,
    ).discover()
    return tuple(r for r in catalog.resources if r.capability_name == capability)


def search_resource(capability):
    return next(r for r in search_resources(capability) if r.resource_type in ("service_bundle", "management_site"))


def ground_search(item, *pairs, verified=False):
    client = BindingClient({"bindings": [
        {"argument": key, "source_type": "literal", "source_id": None, "literal": value}
        for key, value in pairs
    ]})
    ctx = context()
    if verified:
        entity = ConversationEntity(ref="bundle-1", kind="service_bundle", canonical_id="17",
                                    display_name="North", provenance="verified evidence")
        ctx = replace(ctx, entities=(entity,), active_entity_refs={"service_bundle": entity.ref})
        client.proposal = {"bindings": [{"argument": "resource_id", "source_type": "entity",
                                         "source_id": "bundle-1:canonical_id", "literal": None}]}
    resolver = OpenWorldGroundedSelectorResolver(GroundedConversationIntentBuilder(client=client))
    grounded = resolver.ground(
        human_text="Find North or Missing or 17",
        context=ctx, catalog=OpenWorldResourceCatalog(resources=(item,)),
    )
    return resolver, grounded


def search_plan(item):
    return OpenWorldQueryPlan(
        sources=(OpenWorldQuerySource("rows", item.resource_handle, ("id", "name")),),
        relational_plan=GovernedQueryPlan(
            sources=("rows",),
            projections=tuple(QueryProjection(k, QueryField("rows", k)) for k in ("id", "name")),
        ),
        answer_mode="table",
    )


@pytest.mark.parametrize("capability,key,value,expected", [
    (MANAGEMENT_SITE_SEARCH, "name", "North", [17]),
    (MANAGEMENT_SITE_SEARCH, "name", "Missing", []),
    (MANAGEMENT_SITE_SEARCH, "site", "North", [17]),
    (MANAGEMENT_SITE_SEARCH, "site_id", "17", [17]),
    (SERVICE_SERVICE_BUNDLE_SEARCH, "name", "North", [17]),
    (SERVICE_SERVICE_BUNDLE_SEARCH, "name", "Missing", []),
    (SERVICE_SERVICE_BUNDLE_SEARCH, "resource_id", "17", [17]),
])
def test_grounded_filter_reaches_probe_and_query_unchanged(capability, key, value, expected):
    item = search_resource(capability)
    resolver, grounded = ground_search(item, (key, value), verified=key == "resource_id")
    calls = []
    rows = [{"id": 17, "name": "North"}, {"id": 28, "name": "South"}]

    def execute(intent):
        assert intent.capability_name == capability and intent.permission_mode == "observe"
        calls.append(dict(intent.arguments))
        if capability == MANAGEMENT_SITE_SEARCH:
            data = DattoRmmConnector._filter_site_search_result(
                payload={"sites": rows}, arguments=intent.arguments, complete=True,
            )
        else:
            args = adapt_autotask_arguments(capability, intent.arguments)
            filters = json.loads(args["search"])["filter"]
            field = "id" if key == "resource_id" else key
            assert filters == [{"field": field, "op": "eq", "value": value}]
            data = {"items": [row for row in rows if str(row[field]) == value]}
        return SimpleNamespace(
            provider_id=item.provider_id, capability_name=capability, status="succeeded",
            execution_id=f"offline-{len(calls)}", output={"data": data, "coverage_complete": True},
        )

    executor = SimpleNamespace(execute=execute)
    catalog = OpenWorldCatalogEnricher(GovernedSchemaProbe()).enrich(
        catalog=grounded.catalog, executor=executor, selector_references=grounded.enrichment_selectors,
    )
    # A successful empty probe must still be plannable. Only the model response is a fixture.
    fields = ("id", "name")
    proposal = {
        "sources": [{"alias": "rows", "resource_handle": item.resource_handle,
                     "field_paths": list(fields), "selector_reference": None}],
        "projections": [{"name": field, "expression": {"kind": "field", "source": "rows",
                                                        "field_path": field}} for field in fields],
        "answer_mode": "table",
    }
    planned = OpenWorldQueryPlanner(client=BindingClient(proposal)).plan(
        human_text=f"Find {value}", catalog=catalog,
    )
    plan = resolver.bind_plan(
        plan=planned, catalog=catalog, selectors_by_handle=grounded.selectors_by_handle,
    )
    result = OpenWorldExecutionCoordinator(
        OpenWorldEvidenceMaterializer(), DeterministicGovernedQueryEngine(),
    ).execute(plan=plan, catalog=catalog, executor=executor)
    assert calls == [{key: value}, {key: value}]
    assert [row["id"] for row in result.query_result.rows] == expected
    assert result.coverage_complete is True


@pytest.mark.parametrize("pairs", [
    (("name", "North"), ("resource_id", "17")),
    (("name", "17"), ("resource_id", "17")),
    (("name", "invented"),),
    (("page_size", "17"),),
    (("filters", "North"),),
])
def test_rejected_bundle_filter_cannot_become_a_broad_read(pairs):
    with pytest.raises(OpenWorldSelectorGroundingError):
        ground_search(search_resource(SERVICE_SERVICE_BUNDLE_SEARCH), *pairs)


def test_rejected_id_cannot_be_retried_as_an_unfiltered_alias():
    aliases = search_resources(SERVICE_SERVICE_BUNDLE_SEARCH)
    assert {r.resource_type for r in aliases} == {"catalog_item", "service_bundle"}
    assert all(dict(r.selector_source_policy)["resource_id"] == "verified_entity_only" for r in aliases)
    client = BindingClient({"bindings": [{"argument": "resource_id", "source_type": "literal",
                                          "source_id": None, "literal": "17"}]})

    def bind(**kw):
        return client.complete(**kw) if not client.calls else {"bindings": []}

    resolver = OpenWorldGroundedSelectorResolver(GroundedConversationIntentBuilder(
        client=SimpleNamespace(complete=bind),
    ))
    with pytest.raises(OpenWorldSelectorGroundingError):
        resolver.ground(human_text="find 17", context=context(),
                        catalog=OpenWorldResourceCatalog(resources=aliases))


def test_unfiltered_bundle_catalog_still_available():
    item = search_resource(SERVICE_SERVICE_BUNDLE_SEARCH)
    _, grounded = ground_search(item)
    assert grounded.catalog.resources == (item,)
    assert not grounded.selectors_by_handle


def test_site_filter_respects_verified_entity_policy():
    item = replace(search_resource(MANAGEMENT_SITE_SEARCH),
                   selector_source_policy=(("site_id", "verified_entity_only"),))
    with pytest.raises(OpenWorldSelectorGroundingError):
        ground_search(item, ("site_id", "17"))


def test_filter_conflict_is_denied_before_execution():
    item = replace(search_resource(SERVICE_SERVICE_BUNDLE_SEARCH),
                   query_filter_bindings=(("name", "eq", "name"),))
    resolver, grounded = ground_search(item, ("name", "North"))
    plan = search_plan(item)
    predicate = QueryPredicate(QueryField("rows", "name"), "eq", QueryLiteral("South"))
    bound = resolver.bind_plan(
        plan=replace(plan, relational_plan=replace(plan.relational_plan, filters=(predicate,))),
        catalog=grounded.catalog, selectors_by_handle=grounded.selectors_by_handle,
    )
    coordinator = OpenWorldExecutionCoordinator(OpenWorldEvidenceMaterializer(), DeterministicGovernedQueryEngine())
    with pytest.raises(OpenWorldExecutionError, match="conflicts"):
        coordinator.execute(plan=bound, catalog=grounded.catalog, executor=None)


def test_missing_or_changed_search_key_cannot_be_guessed():
    item = search_resource(MANAGEMENT_SITE_SEARCH)
    _, grounded = ground_search(item, ("name", "North"))
    source = search_plan(item).sources[0]
    catalog = OpenWorldResourceCatalog(resources=(replace(item, selector_keys=("site_id",)),))
    coordinator = OpenWorldExecutionCoordinator(OpenWorldEvidenceMaterializer(), DeterministicGovernedQueryEngine())
    for ref in ("North", grounded.selectors_by_handle[item.resource_handle]):
        plan = replace(search_plan(item), sources=(replace(source, selector_reference=ref),))
        with pytest.raises(OpenWorldSchemaError):
            coordinator.execute(plan=plan, catalog=catalog, executor=None)
