import pytest
from dataclasses import replace
from contextlib import nullcontext
from types import SimpleNamespace

from orchestrator.open_world_enrichment import OpenWorldCatalogEnricher
from orchestrator.open_world_schema import DiscoveredField, DiscoveredResourceSchema, OpenWorldResourceCatalog
from orchestrator.open_world_semantic_mapping import OpenWorldSemanticMapper


def resource(name):
    return DiscoveredResourceSchema(
        provider_id="provider", capability_name=f"{name}.search", resource_type=name,
        operation="search", collection_supported=True, selector_keys=(), fields=(),
    )


class Client:
    def __init__(self, result):
        self.result = result

    def complete(self, **kwargs):
        return self.result


class Probe:
    def __init__(self):
        self.calls = []

    def probe(self, *, contribution, **kwargs):
        self.calls.append(contribution.capability_name)
        return type("Result", (), {"fields": (DiscoveredField(name="unseen", path="unseen"),)})()


def test_fieldless_question_can_select_a_resource_without_probing_others():
    a, b = resource("widget"), resource("other")
    catalog = OpenWorldResourceCatalog(resources=(a, b))
    mapper = OpenWorldSemanticMapper(client=Client({
        "information_request": True, "bindings": [], "candidate_resources": [a.resource_handle],
    }))
    classification = mapper.map(human_text="What is the unfamiliar widget attribute?", catalog=catalog)
    probe = Probe()
    enriched = OpenWorldCatalogEnricher(probe=probe).enrich(
        catalog=catalog, executor=object(), resource_handles=frozenset(classification.candidate_resources),
    )
    assert probe.calls == ["widget.search"]
    assert [f.path for f in enriched.resources[0].fields] == ["unseen"]
    assert enriched.resources[1].fields == ()


def test_empty_candidates_do_not_probe_any_provider():
    probe = Probe()
    catalog = OpenWorldResourceCatalog(resources=(resource("a"), resource("b")))
    OpenWorldCatalogEnricher(probe=probe).enrich(catalog=catalog, executor=object(), resource_handles=frozenset())
    assert probe.calls == []


def test_selector_for_one_provider_is_not_reused_for_another():
    a = replace(resource("widget"), collection_supported=False, selector_keys=("resource_id",))
    b = replace(a, provider_id="different-provider")
    probe = Probe()
    OpenWorldCatalogEnricher(probe=probe).enrich(
        catalog=OpenWorldResourceCatalog(resources=(a, b)), executor=object(),
        selector_references={a.resource_handle: "verified-id"},
        resource_handles=frozenset((a.resource_handle, b.resource_handle)),
    )
    assert probe.calls == ["widget.search"]


@pytest.mark.parametrize("candidate_kind", ["unknown", "too_many"])
def test_classifier_cannot_nominate_unknown_or_unbounded_resources(candidate_kind):
    catalog = OpenWorldResourceCatalog(resources=tuple(resource(str(i)) for i in range(5)))
    candidates = ["not-a-handle"] if candidate_kind == "unknown" else [r.resource_handle for r in catalog.resources]
    mapper = OpenWorldSemanticMapper(client=Client({"information_request": True, "bindings": [], "candidate_resources": candidates}))
    with pytest.raises(ValueError, match="resource candidates"):
        mapper.map(human_text="Find information", catalog=catalog)


def test_non_information_cannot_request_probe():
    item = resource("a")
    mapper = OpenWorldSemanticMapper(client=Client({"information_request": False, "bindings": [], "candidate_resources": [item.resource_handle]}))
    with pytest.raises(ValueError):
        mapper.map(human_text="Hello", catalog=OpenWorldResourceCatalog(resources=(item,)))


@pytest.mark.parametrize("coverage, notice", [
    (True, ""),
    (False, "Coverage is incomplete; additional records may exist.\n"),
    (None, "Coverage is not verified; additional records may exist.\n"),
])
def test_teams_flow_limits_live_enrichment_to_nominated_resource(monkeypatch, coverage, notice):
    from orchestrator import open_world_teams_query_flow as module

    a, b = resource("widget"), resource("other")
    catalog = OpenWorldResourceCatalog(resources=(a, b))
    probe = Probe()
    principal = SimpleNamespace(organization_id="org", principal_id="tech", client_id="client", email_address="tech@example.test")
    request = SimpleNamespace(text="What is the widget attribute?", identity=SimpleNamespace(conversation_id="conv", message_id="msg"))
    plan = SimpleNamespace(sources=("one",), relational_plan=SimpleNamespace(joins=()), answer_mode="table")
    query_result = SimpleNamespace(rows=(), columns=())
    fallback = SimpleNamespace(
        request_factory=SimpleNamespace(new_correlation_id=lambda: "correlation"),
        identity_binder=SimpleNamespace(bind=lambda _: principal),
        orchestrator=object(), transport=SimpleNamespace(send=lambda **kw: "sent"),
    )
    grounder = SimpleNamespace(
        ground=lambda **kw: SimpleNamespace(catalog=catalog, enrichment_selectors={}, selectors_by_handle={}),
        bind_plan=lambda **kw: kw["plan"],
    )
    monkeypatch.setattr(module, "unknown_attribution", lambda **kw: None)
    monkeypatch.setattr(module, "human_attribution", lambda **kw: None)
    monkeypatch.setattr(module, "bind_attribution_context", lambda _: nullcontext())
    monkeypatch.setattr(module, "BoundTeamsConversationIntentExecutor", lambda **kw: SimpleNamespace(results=[]))
    monkeypatch.setattr(module, "render_governed_query_result", lambda **kw: "answer")
    flow = module.OpenWorldTeamsQueryFlow(
        fallback=fallback, context_store=SimpleNamespace(get=lambda **kw: None),
        discovery=SimpleNamespace(discover=lambda: catalog),
        enricher=OpenWorldCatalogEnricher(probe=probe),
        classifier=OpenWorldSemanticMapper(client=Client({"information_request": True, "bindings": [], "candidate_resources": [a.resource_handle]})),
        selector_grounder=grounder, planner=SimpleNamespace(plan=lambda **kw: plan),
        coordinator=SimpleNamespace(execute=lambda **kw: SimpleNamespace(query_result=query_result, orchestrations=(), coverage_complete=coverage)),
    )
    result = flow.handle(request)
    assert result.response_text == notice + "answer"
    assert probe.calls == ["widget.search"]
