"""Exercise automatic routing without network, provider credentials or outbound messages."""
from dataclasses import replace
from types import SimpleNamespace as NS
import json

import pytest

from jason_runtime.conversation_experience_cutover import (
    ConversationExperienceCutoverSettings, select_conversation_experience_flow,
)
from kernel.capabilities import CapabilityRegistryService, InMemoryCapabilityRegistry
from orchestrator.model_runtime_adapter import (
    ModelRuntimeAdapter, ollama_extended_generation_schema, validate_extended_local_result,
)
from orchestrator.ollama_reasoning import OllamaStructuredJsonClient
from orchestrator.open_world_discovery import OpenWorldResourceDiscovery
from orchestrator.open_world_schema import DiscoveredField, DiscoveredResourceSchema
from orchestrator.open_world_teams_query_flow import OpenWorldTeamsQueryFlow
from orchestrator.provider_read_capability_catalog import SERVICE_SERVICE_BUNDLE_SEARCH
from orchestrator.resource_capability_catalog import MANAGEMENT_SITE_SEARCH
from orchestrator.teams_conversation_flow import BoundConversationPrincipal


def resource(provider, capability, kind):
    return DiscoveredResourceSchema(
        provider_id=provider, capability_name=capability, resource_type=kind, operation="search",
        selector_keys=("name",), collection_supported=provider in {"autotask", "datto_rmm"},
        fields=tuple(DiscoveredField(key, key, "string") for key in ("id", "name")),
        collection_aliases=("sites",) if capability == MANAGEMENT_SITE_SEARCH else ("service bundles",) if capability == SERVICE_SERVICE_BUNDLE_SEARCH else (kind + "s",),
        named_lookup_aliases=("site", "managed site", "management site") if capability == MANAGEMENT_SITE_SEARCH
            else ("service bundle", "bundle", "recurring service bundle") if capability == SERVICE_SERVICE_BUNDLE_SEARCH else (),
        count_collection_key="sites" if capability == MANAGEMENT_SITE_SEARCH else "",
        count_identity_fields=("uid", "id") if capability == MANAGEMENT_SITE_SEARCH else (),
    )


BUNDLE = resource("autotask", SERVICE_SERVICE_BUNDLE_SEARCH, "service_bundle")
SITE = resource("datto_rmm", MANAGEMENT_SITE_SEARCH, "management_site")
OTHER = resource("outside", "other.search", "other")


def proposal(item):
    fields = ["name", "id"]
    return {
        "sources": [{"alias": "rows", "resource_handle": item.resource_handle,
                     "field_paths": fields, "selector_reference": None}],
        "projections": [{"name": field, "expression": {
            "kind": "field", "source": "rows", "field_path": field, "value": None,
            "amount": None, "unit": None, "direction": None, "output": None,
            "operator": None, "left": None, "right": None,
        }} for field in fields],
        "answer_mode": "table", "limit": None, "filters": [], "group_by": [],
        "aggregates": [], "order_by": [], "lookups": [], "joins": [],
    }


def conversation(tmp_path, monkeypatch, *, enabled="true", principal=BoundConversationPrincipal("tech", "aot")):
    monkeypatch.setenv("JASON_UNIVERSAL_QUERY_ENABLED", enabled)
    for key in ("JASON_PERMISSIVE_DRMM_BASELINE_ENABLED", "JASON_INVESTIGATION_LOOP_ENABLED"):
        monkeypatch.delenv(key, raising=False)
    trace = NS(calls=[], inputs=[], replies=[], sent=[], results=[], fallback=[])
    trace.capabilities = (SITE, BUNDLE, OTHER)
    def infer(*, url, **kwargs):
        assert url == "http://jason-ollama:11434/api/chat"
        trace.inputs.append(json.loads(kwargs["json"]["messages"][1]["content"]))
        return {"message": {"content": json.dumps(trace.replies.pop(0))}}

    def build(*, principal, intent, identity, correlation_id):
        return NS(**vars_for_intent(intent), principal_id=principal.principal_id,
                  organization_id=principal.organization_id, client_id=principal.client_id,
                  correlation_id=correlation_id, requester_kind="human")

    def execute(request):
        trace.calls.append((request.capability_name, dict(request.arguments)))
        assert request.permission_mode == "observe" and request.requested_mode == "deterministic"
        return NS(status="succeeded", execution_id=f"offline-{len(trace.calls)}",
                  capability_name=request.capability_name, correlation_id=request.correlation_id,
                  **trace.results.pop(0))

    client = OllamaStructuredJsonClient(transport=NS(request=infer), model="local",
                                       output_token_limit=4096, context_tokens=32768)
    local = ModelRuntimeAdapter(client=client, schema_adapter=ollama_extended_generation_schema,
                                result_adapter=validate_extended_local_result)
    identity = NS(bind=lambda evidence: principal)
    transport = NS(send=lambda **kw: trace.sent.append(kw) or "local")
    factory = NS(new_correlation_id=lambda: "corr", build=build)
    orch = NS(execute=execute)
    flow = select_conversation_experience_flow(
        settings=ConversationExperienceCutoverSettings(enabled=True, context_db=tmp_path / "ctx.sqlite3"),
        fallback_flow=NS(identity_binder=identity, transport=transport,
                         request_factory=factory, orchestrator=orch),
        capabilities=CapabilityRegistryService(registry=InMemoryCapabilityRegistry()),
        providers=NS(), ollama_url=client.base_url, default_ollama_model=client.model,
        identity_binder=identity, request_factory=factory, orchestrator=orch, transport=transport,
        structured_client=client, query_structured_client=local,
    )
    if isinstance(flow, OpenWorldTeamsQueryFlow):
        assert flow.classifier.client is flow.selector_grounder.builder.client is flow.planner.client is local
        original = flow.fallback
        def registered():
            return tuple(NS(provider_id=r.provider_id, capabilities={r.capability_name},
                            lifecycle_status="available", health_status="healthy",
                            approval_status="pilot" if r.provider_id == "pilot" else "approved")
                         for r in trace.resources)

        def capabilities():
            return tuple(NS(capability_name=r.capability_name, lifecycle_status="pilot", metadata={
                "provider_neutral": "true", "read_only": "true", "operation": "search",
                "selector_keys": "name", "selector_required": "false" if r.collection_supported else "true",
                "resource_types": r.resource_type, "field_paths": "id,name,uid" if r == SITE else "id,name",
                "collection_fact": ",".join(r.collection_aliases),
                "named_lookup_aliases": {r.resource_type: ",".join(r.named_lookup_aliases)},
                "selector_source_policy": dict(r.selector_source_policy),
                "count_collection_key": r.count_collection_key,
                "count_identity_fields": ",".join(r.count_identity_fields),
            }) for r in trace.capabilities)

        discovery = OpenWorldResourceDiscovery(capabilities=NS(list_all=capabilities),
                                               providers=NS(list_all=registered))
        flow = replace(flow, discovery=discovery,
                       fallback=NS(identity_binder=original.identity_binder, transport=original.transport,
                                   orchestrator=original.orchestrator, request_factory=original.request_factory,
                                   handle=lambda request: trace.fallback.append(request) or "ordinary"))
    trace.resources = (SITE, BUNDLE, OTHER)
    return flow, trace


def vars_for_intent(intent):
    return dict(capability_name=intent.capability_name, arguments=intent.arguments,
                permission_mode=intent.permission_mode, requested_mode=intent.execution_mode)


def turn(text):
    return NS(text=text, identity=NS(conversation_id="conv", message_id="msg"))


def classify(item):
    return {"information_request": True, "request_kind": "lookup_table",
            "candidate_resources": [f"{item.resource_type}.{item.operation}.{0 if item == SITE else 1}"]}


def bind(value):
    return {"bindings": [{"argument": "name", "source_type": "literal", "source_id": None, "literal": value}]}


@pytest.mark.parametrize("item,wording", [(SITE, "Show the name and ID of site named"), (BUNDLE, "Show the name and ID of service bundle named")])
@pytest.mark.parametrize("value", ["North Point", "Absent"])
def test_turn_reaches_only_grounded_reader(tmp_path, monkeypatch, item, wording, value):
    flow, tr = conversation(tmp_path, monkeypatch)
    tr.replies = [classify(item), bind(value), {"field_paths": ["name", "id"]}]
    rows = [{"id": 19, "name": value}] if value == "North Point" else []
    tr.results = [dict(provider_id=item.provider_id, output={
        "data": {"sites" if item == SITE else "items": rows}, "coverage_complete": True,
    }) for _ in range(2)]
    result = flow.handle(turn(f"{wording} {value}?"))
    assert tr.calls == [(item.capability_name, {"name": value})] * 2
    assert not tr.fallback and len(result.orchestrations) == 1 and not tr.replies
    assert len(tr.sent) == 1 and ("North Point" in result.response_text) == bool(rows)
    assert "could not establish" not in result.response_text
    assert tr.inputs[0]["resources"]["resources"] == ["management_site.search.0", "service_bundle.search.1"]
    assert tr.inputs[0]["scalar_searches"] == {"management_site.search.0": ["name"], "service_bundle.search.1": ["name"]}
    # The deterministic count path must not alter the reviewed named-model contract.
    assert set(tr.inputs[0]) == {"resources", "scalar_searches", "question"}
    assert tr.inputs[1]["capability"]["description"] == f"Ground one selector for governed resource type {item.resource_type}."
    assert [x["resource_type"] for x in tr.inputs[-1]["resources"]["resources"]] == [item.resource_type]


@pytest.mark.parametrize("fault", ["unknown", "ambiguous", "pilot", "empty", "unbound", "fabricated", "planner"])
def test_invalid_route_cannot_broaden_or_retry(tmp_path, monkeypatch, fault):
    flow, tr = conversation(tmp_path, monkeypatch, principal=None if fault == "unbound" else BoundConversationPrincipal("tech", "aot"))
    if fault in ("ambiguous", "pilot"):
        tr.resources += (replace(BUNDLE, provider_id="pilot" if fault == "pilot" else "outside"),)
    classification = classify(OTHER if fault == "unknown" else BUNDLE)
    if fault == "empty":
        classification["candidate_resources"] = []
    tr.replies = [classification, bind("invented" if fault == "fabricated" else "North"), proposal(SITE)]
    if fault == "planner":
        tr.replies.insert(2, {"field_paths": []})
        tr.results = [dict(provider_id=BUNDLE.provider_id, output={"data": {"items": []}, "coverage_complete": True})]
    answer = flow.handle(turn("Show the name of service bundle North"))
    assert "could not establish" in answer.response_text
    assert tr.calls == ([(BUNDLE.capability_name, {"name": "North"})] if fault == "planner" else [])
    assert not tr.fallback


def test_ordinary_chat_and_rollback(tmp_path, monkeypatch):
    flow, tr = conversation(tmp_path, monkeypatch)
    tr.replies = [{"information_request": False, "request_kind": "other", "candidate_resources": []}]
    assert flow.handle(turn("Hello")) == "ordinary"
    assert not tr.calls and not tr.sent
    off, _ = conversation(tmp_path, monkeypatch, enabled="false")
    assert not isinstance(off, OpenWorldTeamsQueryFlow)


@pytest.mark.parametrize("principal", [BoundConversationPrincipal("tech", "aot", "client"),
                                       BoundConversationPrincipal("other", "other-org")])
def test_outside_internal_scope_keeps_existing_experience(tmp_path, monkeypatch, principal):
    flow, tr = conversation(tmp_path, monkeypatch, principal=principal)
    assert flow.handle(turn("Search sites")) == "ordinary"
    assert not tr.inputs and not tr.calls


@pytest.mark.parametrize("providers", [[], ["outside"], ["autotask", "datto_rmm", "outside"], None])
def test_altered_reader_profile_cannot_start(tmp_path, monkeypatch, providers):
    from jason_runtime import conversation_experience_cutover as module
    path = tmp_path / "config"
    path.mkdir()
    monkeypatch.setattr(module, "__file__", str(tmp_path / "a/b/c/d/module.py"))
    (path / "universal-query-activation.json").write_text(json.dumps({
        "schema_version": "1.1", "profile": "aot-internal-read-v1", "provider_ids": providers,
    }))
    with pytest.raises(RuntimeError, match="Unreviewed"):
        conversation(tmp_path, monkeypatch)


@pytest.mark.parametrize("operational", [True, False])
def test_no_scoped_resources_preserves_chat_but_cannot_read(tmp_path, monkeypatch, operational):
    flow, tr = conversation(tmp_path, monkeypatch)
    tr.resources = (OTHER,)
    tr.replies = [{"information_request": operational, "bindings": [], "candidate_resources": []}]
    result = flow.handle(turn("List sites" if operational else "Hello"))
    assert tr.inputs[0]["resources"]["resources"] == [] and not tr.calls
    if operational:
        assert "could not establish" in result.response_text and not tr.fallback
    else:
        assert result == "ordinary"


@pytest.mark.parametrize("fault", ["two_filters", "foreign_label", "invented_field", "false_with_label"])
def test_bounded_local_contract_rejects_invalid_output(tmp_path, monkeypatch, fault):
    flow, tr = conversation(tmp_path, monkeypatch)
    tr.replies = [classify(SITE), bind("North Point"), {"field_paths": ["name"]}]
    if fault == "two_filters":
        tr.replies[1]["bindings"] *= 2
    elif fault == "foreign_label":
        tr.replies[0]["candidate_resources"] = ["management_site.search.1"]
    elif fault == "false_with_label":
        tr.replies[0]["information_request"] = False
    else:
        tr.replies[-1]["field_paths"] = ["invented"]
        tr.results = [dict(provider_id=SITE.provider_id, output={"data": {"sites": []}, "coverage_complete": True})]
    reply = flow.handle(turn("Show the name of the site named North Point."))
    assert "could not establish" in reply.response_text
    assert tr.calls == ([(SITE.capability_name, {"name": "North Point"})] if fault == "invented_field" else [])
    assert not tr.fallback


def test_full_plan_is_available_when_plain_columns_are_insufficient(tmp_path, monkeypatch):
    flow, tr = conversation(tmp_path, monkeypatch)
    tr.replies = [classify(SITE), bind("Sample Hill"), {"field_paths": []}, proposal(SITE)]
    tr.results = [dict(provider_id=SITE.provider_id, output={
        "data": {"sites": [{"id": 28, "name": "Sample Hill"}]}, "coverage_complete": True,
    }) for _ in range(2)]
    result = flow.handle(turn("Show the ID and name of site named Sample Hill."))
    assert not tr.replies and len(tr.inputs) == 4
    assert tr.calls == [(SITE.capability_name, {"name": "Sample Hill"})] * 2
    assert "Sample Hill" in result.response_text and not tr.fallback


@pytest.mark.parametrize("kind", ["lookup_table", "other"])
def test_missing_search_filter_cannot_become_collection(tmp_path, monkeypatch, kind):
    flow, tr = conversation(tmp_path, monkeypatch)
    tr.replies = [dict(classify(BUNDLE), request_kind=kind), {"bindings": []}]
    result = flow.handle(turn("Show the name of service bundle North"))
    assert "could not establish" in result.response_text
    assert len(tr.inputs) == 2 and not tr.calls and not tr.fallback


def test_explicit_unfiltered_collection_still_uses_full_plan(tmp_path, monkeypatch):
    flow, tr = conversation(tmp_path, monkeypatch)
    tr.replies = [dict(classify(BUNDLE), request_kind="whole_collection"), {"bindings": []}, proposal(BUNDLE)]
    tr.results = [dict(provider_id=BUNDLE.provider_id, output={
        "data": {"items": [{"id": 14, "name": "Sample Hill"}]}, "coverage_complete": True,
    }) for _ in range(2)]
    result = flow.handle(turn("Show names and IDs of all service bundles."))
    assert tr.calls == [(BUNDLE.capability_name, {})] * 2
    assert "Sample Hill" in result.response_text and not tr.fallback


def test_partial_grounding_rejects_all_before_first_probe(tmp_path, monkeypatch):
    flow, tr = conversation(tmp_path, monkeypatch)
    labels = classify(SITE)["candidate_resources"] + classify(BUNDLE)["candidate_resources"]
    tr.replies = [dict(classify(BUNDLE), candidate_resources=labels, request_kind="other"), {"bindings": []}, bind("North")]
    result = flow.handle(turn("Show site and service bundle North."))
    assert "could not establish" in result.response_text and not tr.calls and not tr.fallback


@pytest.mark.parametrize("question", ["How many sites are named North?", "Which sites named North have ID over 5?"])
def test_analytical_question_cannot_use_plain_columns(tmp_path, monkeypatch, question):
    flow, tr = conversation(tmp_path, monkeypatch)
    tr.replies = [dict(classify(SITE), request_kind="other"), bind("North"), {"field_paths": ["id"]}]
    tr.results = [dict(provider_id=SITE.provider_id, output={"data": {"sites": []}, "coverage_complete": True})]
    result = flow.handle(turn(question))
    assert "could not establish" in result.response_text
    assert tr.calls == [(SITE.capability_name, {"name": "North"})] and not tr.fallback


def test_plain_lookup_cannot_nominate_several_sources(tmp_path, monkeypatch):
    flow, tr = conversation(tmp_path, monkeypatch)
    labels = classify(SITE)["candidate_resources"] + classify(BUNDLE)["candidate_resources"]
    tr.replies = [dict(classify(SITE), candidate_resources=labels)]
    result = flow.handle(turn("Show the name of site North?"))
    assert "could not establish" in result.response_text
    assert len(tr.inputs) == 1 and not tr.calls and not tr.fallback


@pytest.mark.parametrize("kind,value", [("lookup_table", None), ("other", "invented"),
                                        ("whole_collection", "invented"), ("whole_collection", "North")])
def test_collection_never_broadens_a_rejected_filter(tmp_path, monkeypatch, kind, value):
    flow, tr = conversation(tmp_path, monkeypatch)
    company = resource("autotask", "service.company.search", "company")
    tr.resources = tr.capabilities = (company,)
    tr.replies = [
        {"information_request": True, "request_kind": kind, "candidate_resources": ["company.search.0"]},
        bind(value) if value else {"bindings": []},
    ]
    result = flow.handle(turn("Show the company North"))
    assert "could not establish" in result.response_text
    assert len(tr.inputs) == (2 if kind == "other" else 1) and not tr.calls and not tr.fallback


def test_wrong_generic_resource_cannot_execute_a_plain_search(tmp_path, monkeypatch):
    flow, tr = conversation(tmp_path, monkeypatch)
    endpoint = resource("datto_rmm", "management.endpoint.search", "endpoint")
    tr.resources = tr.capabilities = (endpoint,)
    tr.replies = [
        {"information_request": True, "request_kind": "lookup_table",
         "candidate_resources": ["endpoint.search.0"]}, bind("North Point"),
    ]
    result = flow.handle(turn("Which site is named North Point?"))
    assert "could not establish" in result.response_text
    assert len(tr.inputs) == 1 and not tr.calls and not tr.fallback


@pytest.mark.parametrize("wording", ["Thanks for the help!", "Thank you very much.", "Thanks"])
def test_standalone_gratitude_bypasses_provider_and_models(tmp_path, monkeypatch, wording):
    flow, tr = conversation(tmp_path, monkeypatch)
    result = flow.handle(turn(wording))
    assert result.response_text == "You're welcome."
    assert not tr.calls and not tr.inputs and not tr.fallback
    assert len(tr.sent) == 1 and not result.orchestrations


def test_thanks_and_a_request_still_reaches_governed_reader(tmp_path, monkeypatch):
    flow, tr = conversation(tmp_path, monkeypatch)
    tr.replies = []  # No model needed for an explicit single named lookup.
    tr.results = [dict(provider_id=SITE.provider_id, output={
        "data": {"sites": [{"id": 28, "name": "North"}]}, "coverage_complete": True,
    })]
    result = flow.handle(turn("Thanks for the help! Which site is named North?"))
    assert tr.calls == [(SITE.capability_name, {"name": "North"})]
    assert "North" in result.response_text and not tr.fallback and not tr.inputs


@pytest.mark.parametrize("size,coverage", [(0,True), (2,True), (2,False), (2,None)])
def test_explicit_collection_count_uses_only_one_complete_governed_read(tmp_path, monkeypatch, size, coverage):
    flow, tr = conversation(tmp_path, monkeypatch)
    tr.replies = []  # Local model intentionally unavailable; exact count is deterministic.
    tr.results = [dict(provider_id=SITE.provider_id, output={
        "data": {"sites": [{"id": n, "name": f"Sample {n}"} for n in range(size)]},
        "coverage_complete": coverage,
    })]
    answer = flow.handle(turn("How many Datto RMM sites are there?"))
    assert tr.calls == [(SITE.capability_name, {})] and not tr.replies and not tr.fallback
    assert not tr.inputs  # Exact count never calls the model.
    if coverage is True:
        assert answer.response_text == str(size)
    else:
        assert "total cannot be verified" in answer.response_text
    if coverage is not True:
        assert str(size) not in answer.response_text


@pytest.mark.parametrize("fault", ["named_filter", "fabricated", "selector_required", "multiple", "unknown", "scope"])
def test_count_does_not_broaden_or_use_unapproved_resource(tmp_path, monkeypatch, fault):
    flow, tr = conversation(tmp_path, monkeypatch,
        principal=BoundConversationPrincipal("tech", "other") if fault == "scope" else BoundConversationPrincipal("tech", "aot"))
    nomination = dict(classify(SITE), request_kind="collection_count")
    if fault == "selector_required":
        tr.capabilities = (replace(SITE, collection_supported=False), BUNDLE, OTHER)
    if fault == "multiple":
        nomination["candidate_resources"] += classify(BUNDLE)["candidate_resources"]
    if fault == "unknown":
        nomination["candidate_resources"] = ["unknown.search.0"]
    tr.replies = [nomination, bind("North" if fault == "named_filter" else "invented")]
    result = flow.handle(turn("How many sites are named North?"))
    assert not tr.calls
    if fault == "scope":
        assert result == "ordinary" and not tr.inputs
    else:
        assert "could not establish" in result.response_text and not tr.fallback


def test_real_site_capability_metadata_matches_complete_connector_contract():
    from datetime import datetime, timezone
    from orchestrator.resource_capability_catalog import management_site_search
    cap = management_site_search(datetime.now(timezone.utc))
    providers = NS(list_all=lambda: (NS(provider_id="datto_rmm", capabilities={cap.capability_name},
        lifecycle_status="available", health_status="healthy", approval_status="approved"),))
    catalog = OpenWorldResourceDiscovery(capabilities=NS(list_all=lambda: (cap,)), providers=providers).discover()
    site, = catalog.resources
    assert site.collection_supported and site.selector_keys == ("name", "site", "site_id")
    assert "uid" in {f.path for f in site.fields}
    assert "site" in site.named_lookup_aliases
    assert site.collection_aliases == ("sites",) and site.count_collection_key == "sites"
    assert site.count_identity_fields == ("uid", "id")


@pytest.mark.parametrize("data", [{"id": 14}, {"sites": None, "id": 14},
        {"sites": [{"id": 14}], "items": [{"id": 19}]},
        {"sites": [{"id": 14}, "not a record"]},
        {"sites": None, "items": [{"id": 14}]}, {"other": [{"id": 14}]},
        {"sites": [{"name": "missing"}]}, {"sites": [{"id": 1}, {"id": "1"}]},
        {"sites": [{"id": 1}, {"uid": "two"}]}])
def test_count_rejects_non_collection_or_ambiguous_evidence(tmp_path, monkeypatch, data):
    flow, tr = conversation(tmp_path, monkeypatch)
    tr.replies = []
    tr.results = [dict(provider_id=SITE.provider_id, output={"data": data, "coverage_complete": True})]
    answer = flow.handle(turn("How many Datto RMM sites are there?"))
    assert tr.calls == [(SITE.capability_name, {})]
    assert "could not establish" in answer.response_text and not tr.fallback


@pytest.mark.parametrize("question", ["How many sites are named North?", "How many sites have agents?",
    "Count all sites except North", "How many sites are there and list their addresses?",
    "List all sites where name is North", "Show company North"])
@pytest.mark.parametrize("kind", ["collection_count", "whole_collection"])
def test_correlated_model_omission_cannot_expand_filtered_or_compound_query(tmp_path, monkeypatch, question, kind):
    flow, tr = conversation(tmp_path, monkeypatch)
    tr.replies = [dict(classify(SITE), request_kind=kind), {"bindings": []}]
    answer = flow.handle(turn(question))
    assert "could not establish" in answer.response_text and not tr.calls and not tr.fallback
    assert len(tr.inputs) == 1


@pytest.mark.parametrize("question", ["Count all Datto RMM sites", "How many sites do we have?",
    "What is the total number of Datto RMM sites?"])
def test_explicit_alternate_counts(tmp_path, monkeypatch, question):
    flow, tr = conversation(tmp_path, monkeypatch)
    tr.replies = []
    tr.results = [dict(provider_id=SITE.provider_id, output={
        "data": {"sites": [{"uid": "one"}, {"uid": "two"}]}, "coverage_complete": True})]
    answer = flow.handle(turn(question))
    assert answer.response_text == "2" and tr.calls == [(SITE.capability_name, {})] and not tr.inputs


def test_unregistered_count_contract_is_denied(tmp_path, monkeypatch):
    flow, tr = conversation(tmp_path, monkeypatch)
    tr.replies = [dict(classify(BUNDLE), request_kind="collection_count"), {"bindings": []}]
    answer = flow.handle(turn("How many service bundles are there?"))
    assert "could not establish" in answer.response_text and not tr.calls


def test_count_ambiguous_catalog_cannot_pick_one_of_multiple_matching_contracts(tmp_path, monkeypatch):
    flow, tr = conversation(tmp_path, monkeypatch)
    other = replace(SITE, capability_name="other.sites.search", resource_type="other_site")
    tr.capabilities = tr.resources = (SITE, other)
    tr.replies = [dict(classify(SITE), request_kind="collection_count"), {"bindings": []}]
    answer = flow.handle(turn("How many sites are there?"))
    assert "could not establish" in answer.response_text and not tr.calls


def test_positive_named_compound_retains_governed_relational_planner(tmp_path, monkeypatch):
    flow, tr = conversation(tmp_path, monkeypatch)
    labels = classify(SITE)["candidate_resources"] + classify(BUNDLE)["candidate_resources"]
    compiled = proposal(SITE)
    other = proposal(BUNDLE)
    other["sources"][0]["alias"] = "bundle"
    compiled["sources"] += other["sources"]
    other["projections"][0]["name"] = "bundle_name"
    other["projections"][0]["expression"]["source"] = "bundle"
    compiled["projections"] = [compiled["projections"][0], other["projections"][0]]
    compiled["joins"] = [{"kind": "inner", "left": compiled["projections"][0]["expression"],
                         "right": other["projections"][0]["expression"]}]
    tr.replies = [dict(classify(SITE), candidate_resources=labels, request_kind="other"),
                  bind("North"), bind("North"), compiled]
    site_result = dict(provider_id=SITE.provider_id, output={
        "data": {"sites": [{"id": 1, "name": "North"}]}, "coverage_complete": True})
    bundle_result = dict(provider_id=BUNDLE.provider_id, output={
        "data": {"items": [{"id": 2, "name": "North"}]}, "coverage_complete": True})
    tr.results = [site_result, bundle_result, site_result, bundle_result]
    answer = flow.handle(turn("Compare the names of site North and service bundle North."))
    assert "North" in answer.response_text and not tr.fallback and not tr.replies
    assert tr.calls == [(SITE.capability_name, {"name": "North"}),
                        (BUNDLE.capability_name, {"name": "North"})] * 2


@pytest.mark.parametrize("item,wording", [(SITE, "Which site is named"), (BUNDLE, "Find service bundle"),
    (SITE, "Look up the Datto RMM managed site"), (BUNDLE, "Find the Autotask recurring service bundle called")])
@pytest.mark.parametrize("value", ["North Point", "Absent"])
def test_explicit_named_lookup_needs_no_model(tmp_path, monkeypatch, item, wording, value):
    flow, tr = conversation(tmp_path, monkeypatch)
    # A real local-model failure previously chose the site label for a service
    # bundle. An explicit unique alias must not ask or allow the model to override.
    nomination=classify(SITE)
    if item==BUNDLE and value=="Absent":
        nomination["candidate_resources"]+=classify(BUNDLE)["candidate_resources"]
    tr.replies = [nomination, bind("North Point"), {"field_paths": ["name"]}]
    rows=[{"id": 19, "name": value}] if value=="North Point" else []
    tr.results=[dict(provider_id=item.provider_id,output={
        "data":{"sites" if item==SITE else "items":rows}, "coverage_complete":True})]
    answer=flow.handle(turn(f"{wording} {value}?"))
    assert tr.calls==[(item.capability_name,{"name":value})]
    assert len(tr.replies)==3 and not tr.inputs and not tr.fallback
    assert "could not establish" not in answer.response_text
    assert ("North Point" in answer.response_text)==bool(rows)


@pytest.mark.parametrize("question,name", [('Find service bundle "North and South"', "North and South"),
    ("Locate the service bundle called 'O’Brien & Co.'?", "O’Brien & Co."),
    ('Which site is called "North?"?', "North?")])
def test_quoted_name_preserves_verbatim_selector(tmp_path, monkeypatch, question, name):
    flow,tr=conversation(tmp_path,monkeypatch)
    item=SITE if question.startswith("Which site") else BUNDLE
    tr.results=[dict(provider_id=item.provider_id,output={
        "data":{"sites" if item==SITE else "items":[{"name":name}]}, "coverage_complete":True})]
    answer=flow.handle(turn(question))
    assert tr.calls==[(item.capability_name,{"name":name})] and not tr.inputs
    assert name in answer.response_text


def test_ambiguous_named_alias_denies_before_model_or_provider(tmp_path, monkeypatch):
    flow,tr=conversation(tmp_path,monkeypatch)
    other=replace(BUNDLE,capability_name="other.search",resource_type="other_site",named_lookup_aliases=("site",))
    tr.capabilities=tr.resources=(SITE,other)
    answer=flow.handle(turn("Find site North"))
    assert "could not establish" in answer.response_text and not tr.inputs and not tr.calls


def test_named_lookup_never_bypasses_verified_entity_only_selector(tmp_path, monkeypatch):
    flow,tr=conversation(tmp_path,monkeypatch)
    restricted=replace(BUNDLE,selector_source_policy=(("name","verified_entity_only"),))
    tr.capabilities=tr.resources=(restricted,SITE)
    answer=flow.handle(turn("Find service bundle North"))
    assert "could not establish" in answer.response_text and not tr.inputs and not tr.calls


@pytest.mark.parametrize("question", ["Find service bundle North and site South",
    "Find service bundle North where ID is over 5", 'Find service bundle "North" and show prices'])
def test_filtered_or_compound_named_question_does_not_enter_plain_route(tmp_path, monkeypatch, question):
    flow,tr=conversation(tmp_path,monkeypatch)
    tr.replies=[dict(classify(BUNDLE),request_kind="other"),{"bindings":[]}]
    answer=flow.handle(turn(question))
    assert "could not establish" in answer.response_text and not tr.calls and tr.inputs


def test_actual_bundle_alias_is_bound_to_canonical_resource_type():
    from datetime import datetime, timezone
    from orchestrator.provider_read_capability_catalog import _capability_definitions
    cap=next(c for c in _capability_definitions(datetime.now(timezone.utc))
             if c.capability_name==SERVICE_SERVICE_BUNDLE_SEARCH)
    providers=NS(list_all=lambda:(NS(provider_id="autotask",capabilities={cap.capability_name},
        lifecycle_status="available",health_status="healthy",approval_status="approved"),))
    catalog=OpenWorldResourceDiscovery(capabilities=NS(list_all=lambda:(cap,)),providers=providers).discover()
    by_kind={r.resource_type:r for r in catalog.resources}
    assert "service bundle" in by_kind["service_bundle"].named_lookup_aliases
    assert not by_kind["catalog_item"].named_lookup_aliases


def test_unavailable_registered_explicit_target_cannot_substitute_site(tmp_path, monkeypatch):
    flow,tr=conversation(tmp_path,monkeypatch)
    # Service bundle remains registered but no Autotask execution provider is available.
    tr.resources=(SITE,OTHER)
    tr.replies=[classify(SITE),bind("North"),{"field_paths":["name"]}]
    answer=flow.handle(turn("Find service bundle North"))
    assert "could not establish" in answer.response_text and not tr.calls and not tr.inputs


def test_ambiguous_registered_target_remains_denied_when_one_provider_missing(tmp_path, monkeypatch):
    flow,tr=conversation(tmp_path,monkeypatch)
    other=replace(BUNDLE,capability_name="other.site.search",resource_type="other_site",named_lookup_aliases=("site",))
    tr.capabilities=(SITE,other)
    tr.resources=(SITE,)
    answer=flow.handle(turn("Find site North"))
    assert "could not establish" in answer.response_text and not tr.calls and not tr.inputs


def test_excluded_registered_explicit_target_cannot_substitute_site(tmp_path, monkeypatch):
    flow,tr=conversation(tmp_path,monkeypatch)
    tr.resources=(SITE,replace(BUNDLE,provider_id="outside"))
    tr.replies=[classify(SITE),bind("North"),{"field_paths":["name"]}]
    answer=flow.handle(turn("Find service bundle North"))
    assert "could not establish" in answer.response_text and not tr.calls and not tr.inputs


@pytest.mark.parametrize("question", ["Find service bundle North for client A",
    "Find service bundle North and site South", 'Find service bundle "North" and show prices',
    "Find service bundle North in Virginia", "Find service bundle 123"])
def test_ambiguous_tail_cannot_be_reclassified_as_plain_lookup(tmp_path, monkeypatch, question):
    flow,tr=conversation(tmp_path,monkeypatch)
    tr.replies=[classify(BUNDLE),bind("North"),{"field_paths":["name"]}]
    answer=flow.handle(turn(question))
    assert "could not establish" in answer.response_text and not tr.calls and len(tr.inputs)==1


def test_qualified_named_lookup_uses_full_relational_plan(tmp_path, monkeypatch):
    flow,tr=conversation(tmp_path,monkeypatch)
    tr.replies=[dict(classify(SITE),request_kind="other"),bind("Sample Hill"),proposal(SITE)]
    tr.results=[dict(provider_id=SITE.provider_id,output={
        "data":{"sites":[{"id":28,"name":"Sample Hill"}]},"coverage_complete":True}) for _ in range(2)]
    answer=flow.handle(turn("Find the site named Sample Hill and display its ID and name."))
    assert "Sample Hill" in answer.response_text and not tr.fallback and not tr.replies
    assert tr.calls==[(SITE.capability_name,{"name":"Sample Hill"})]*2


@pytest.mark.parametrize("coverage", [False,None])
def test_named_no_match_retains_unverified_coverage_warning(tmp_path, monkeypatch, coverage):
    flow,tr=conversation(tmp_path,monkeypatch)
    tr.results=[dict(provider_id=BUNDLE.provider_id,output={
        "data":{"items":[]},"coverage_complete":coverage})]
    answer=flow.handle(turn("Find service bundle Absent"))
    assert tr.calls==[(BUNDLE.capability_name,{"name":"Absent"})] and not tr.inputs
    assert "additional records may exist" in answer.response_text
