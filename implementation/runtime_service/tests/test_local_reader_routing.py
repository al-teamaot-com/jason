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
        selector_keys=("name",), collection_supported=provider == "autotask",
        fields=tuple(DiscoveredField(key, key, "string") for key in ("id", "name")),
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
                "selector_keys": "name", "selector_required": "false" if r == BUNDLE else "true",
                "resource_types": r.resource_type, "field_paths": "id,name",
            }) for r in (SITE, BUNDLE, OTHER))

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
    return {"information_request": True, "bindings": [], "candidate_resources": [item.resource_handle]}


def bind(value):
    return {"bindings": [{"argument": "name", "source_type": "literal", "source_id": None, "literal": value}]}


@pytest.mark.parametrize("item,wording", [(SITE, "Which site is named"), (BUNDLE, "Find service bundle")])
@pytest.mark.parametrize("value", ["North Point", "Absent"])
def test_turn_reaches_only_grounded_reader(tmp_path, monkeypatch, item, wording, value):
    flow, tr = conversation(tmp_path, monkeypatch)
    tr.replies = [classify(item), bind(value), proposal(item)]
    rows = [{"id": 19, "name": value}] if value == "North Point" else []
    tr.results = [dict(provider_id=item.provider_id, output={
        "data": {"sites" if item == SITE else "items": rows}, "coverage_complete": True,
    }) for _ in range(2)]
    result = flow.handle(turn(f"{wording} {value}?"))
    assert tr.calls == [(item.capability_name, {"name": value})] * 2
    assert not tr.fallback and len(result.orchestrations) == 1 and not tr.replies
    assert len(tr.sent) == 1 and ("North Point" in result.response_text) == bool(rows)
    assert "could not establish" not in result.response_text
    assert {x["resource_type"] for x in tr.inputs[0]["resources"]["resources"]} == {"service_bundle","management_site"}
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
        tr.results = [dict(provider_id=BUNDLE.provider_id, output={"data": {"items": []}, "coverage_complete": True})]
    answer = flow.handle(turn("Find service bundle North"))
    assert "could not establish" in answer.response_text
    assert tr.calls == ([(BUNDLE.capability_name, {"name": "North"})] if fault == "planner" else [])
    assert not tr.fallback


def test_ordinary_chat_and_rollback(tmp_path, monkeypatch):
    flow, tr = conversation(tmp_path, monkeypatch)
    tr.replies = [{"information_request": False, "bindings": [], "candidate_resources": []}]
    assert flow.handle(turn("Thanks")) == "ordinary"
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
    result = flow.handle(turn("List sites" if operational else "Thanks"))
    assert tr.inputs[0]["resources"]["resources"] == [] and not tr.calls
    if operational:
        assert "could not establish" in result.response_text and not tr.fallback
    else:
        assert result == "ordinary"
