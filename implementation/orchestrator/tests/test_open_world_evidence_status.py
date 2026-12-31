from types import SimpleNamespace

import pytest

from orchestrator.contracts import OrchestrationStatus
from orchestrator.governed_schema_probe import GovernedSchemaProbe, GovernedSchemaProbeError
from orchestrator.open_world_evidence_materialization import OpenWorldEvidenceError, OpenWorldEvidenceMaterializer
from orchestrator.open_world_query_planning import OpenWorldQuerySource
from orchestrator.open_world_schema import DiscoveredResourceSchema
from orchestrator.query_source_discovery import QuerySourceContribution


def resource():
    return DiscoveredResourceSchema(provider_id="p", capability_name="x.search", resource_type="x",
                                    operation="search", collection_supported=True, selector_keys=(), fields=())


def result(status, output=None):
    return SimpleNamespace(status=status, provider_id="p", capability_name="x.search", execution_id="e",
                           output={"data": {"items": [{"name": "found"}]}} if output is None else output)


def source(item):
    return OpenWorldQuerySource(alias="x", resource_handle=item.resource_handle, field_paths=("name",))


def test_successful_real_enum_status_produces_evidence():
    item = resource()
    dataset = OpenWorldEvidenceMaterializer().materialize(source=source(item), resource=item, results=(result(OrchestrationStatus.SUCCEEDED),))
    assert dataset.records[0].facts == {"name": "found"}


@pytest.mark.parametrize("status", [OrchestrationStatus.DENIED, OrchestrationStatus.FAILED, OrchestrationStatus.APPROVAL_REQUIRED])
def test_non_success_never_becomes_an_empty_result(status):
    item = resource()
    with pytest.raises(OpenWorldEvidenceError, match="did not succeed"):
        OpenWorldEvidenceMaterializer().materialize(source=source(item), resource=item, results=(result(status),))


@pytest.mark.parametrize("results", [(), (result(OrchestrationStatus.SUCCEEDED, {}),)])
def test_missing_result_or_data_does_not_look_like_an_empty_collection(results):
    item = resource()
    with pytest.raises(OpenWorldEvidenceError, match="missing"):
        OpenWorldEvidenceMaterializer().materialize(source=source(item), resource=item, results=results)


def test_successful_empty_collection_remains_valid():
    item = resource()
    empty = result(OrchestrationStatus.SUCCEEDED, {"data": {"items": []}})
    assert OpenWorldEvidenceMaterializer().materialize(source=source(item), resource=item, results=(empty,)).records == ()


def test_complete_result_bound_rejects_truncation_instead_of_returning_partial_data():
    item = resource()
    exact = result(OrchestrationStatus.SUCCEEDED, {"data": {"items": [{"name": "one"}, {"name": "two"}]}})
    dataset = OpenWorldEvidenceMaterializer(max_records=2).materialize(source=source(item), resource=item, results=(exact,))
    assert len(dataset.records) == 2
    overflow = result(OrchestrationStatus.SUCCEEDED, {"data": {"items": [{"name": "one"}, {"name": "two"}, {"name": "three"}]}})
    with pytest.raises(OpenWorldEvidenceError, match="complete-result bound"):
        OpenWorldEvidenceMaterializer(max_records=2).materialize(source=source(item), resource=item, results=(overflow,))


def test_complete_result_bound_applies_across_multiple_governed_responses():
    item = resource()
    first = result(OrchestrationStatus.SUCCEEDED, {"data": {"items": [{"name": "one"}, {"name": "two"}]}})
    second = result(OrchestrationStatus.SUCCEEDED, {"data": {"items": [{"name": "three"}]}})
    with pytest.raises(OpenWorldEvidenceError, match="complete-result bound"):
        OpenWorldEvidenceMaterializer(max_records=2).materialize(source=source(item), resource=item, results=(first, second))


@pytest.mark.parametrize("field,value", [
    ("provider_id", None), ("provider_id", "other-provider"),
    ("capability_name", ""), ("capability_name", "other.search"), ("execution_id", ""),
])
def test_unattributed_or_mismatched_success_is_not_evidence(field, value):
    item = resource()
    observed = result(OrchestrationStatus.SUCCEEDED)
    setattr(observed, field, value)
    with pytest.raises(OpenWorldEvidenceError):
        OpenWorldEvidenceMaterializer().materialize(source=source(item), resource=item, results=(observed,))


def test_cross_provider_resource_binding_is_rejected():
    item = resource()
    wrong = OpenWorldQuerySource(alias="x", resource_handle="other-resource", field_paths=("name",))
    with pytest.raises(OpenWorldEvidenceError, match="resource binding mismatch"):
        OpenWorldEvidenceMaterializer().materialize(source=wrong, resource=item, results=(result(OrchestrationStatus.SUCCEEDED),))


def test_schema_probe_accepts_real_success_enum_and_rejects_denial():
    contribution = QuerySourceContribution(provider_id="p", capability_name="x.search", resource_type="x",
        canonical_facts=("name",), operation="search", selector_keys=(), selector_required=False, collection_scope="test")
    probe = GovernedSchemaProbe()
    execute = lambda status: SimpleNamespace(execute=lambda intent: result(status))
    found = probe.probe(contribution=contribution, executor=execute(OrchestrationStatus.SUCCEEDED))
    assert "name" in {field.path for field in found.fields}
    with pytest.raises(GovernedSchemaProbeError, match="did not succeed"):
        probe.probe(contribution=contribution, executor=execute(OrchestrationStatus.DENIED))


@pytest.mark.parametrize("field,value", [("provider_id", None), ("provider_id", "other"), ("capability_name", "")])
def test_schema_probe_rejects_unattributed_or_mismatched_evidence(field, value):
    contribution = QuerySourceContribution(provider_id="p", capability_name="x.search", resource_type="x",
        canonical_facts=("name",), operation="search", selector_keys=(), selector_required=False, collection_scope="test")
    observed = result(OrchestrationStatus.SUCCEEDED)
    setattr(observed, field, value)
    with pytest.raises(GovernedSchemaProbeError, match="provenance mismatch"):
        GovernedSchemaProbe().probe(contribution=contribution, executor=SimpleNamespace(execute=lambda intent: observed))


@pytest.mark.parametrize("data", [7, "unexpected", {"items": [{"name": "one"}, "unexpected"]}])
def test_nonempty_unsupported_records_do_not_look_complete(data):
    item = resource()
    observed = result(OrchestrationStatus.SUCCEEDED, {"data": data})
    with pytest.raises(OpenWorldEvidenceError, match="shape is unsupported"):
        OpenWorldEvidenceMaterializer().materialize(source=source(item), resource=item, results=(observed,))


def test_nonempty_record_with_no_requested_fields_is_not_omitted():
    item = resource()
    observed = result(OrchestrationStatus.SUCCEEDED, {"data": {"items": [{"other": "value"}]}})
    with pytest.raises(OpenWorldEvidenceError, match="no requested fields"):
        OpenWorldEvidenceMaterializer().materialize(source=source(item), resource=item, results=(observed,))


@pytest.mark.parametrize("signal, expected", [(True, True), (False, False), (None, None)])
def test_coverage_is_taken_only_from_governed_result_metadata(signal, expected):
    item = resource()
    observed = result(OrchestrationStatus.SUCCEEDED, {
        "data": {"items": [{"name": "one"}], "next_page": "fixture-more", "coverage_complete": True},
        "coverage_complete": signal,
    })
    dataset = OpenWorldEvidenceMaterializer().materialize(source=source(item), resource=item, results=(observed,))
    assert dataset.coverage_complete is expected


def test_mixed_coverage_never_becomes_complete():
    item = resource()
    complete = result(OrchestrationStatus.SUCCEEDED, {"data": {"items": [{"name": "one"}]}, "coverage_complete": True})
    unknown = result(OrchestrationStatus.SUCCEEDED, {"data": {"items": [{"name": "two"}]}})
    dataset = OpenWorldEvidenceMaterializer().materialize(source=source(item), resource=item, results=(complete, unknown))
    assert dataset.coverage_complete is None


def test_malformed_coverage_is_rejected():
    item = resource()
    observed = result(OrchestrationStatus.SUCCEEDED, {"data": {"items": []}, "coverage_complete": "true"})
    with pytest.raises(OpenWorldEvidenceError, match="coverage is invalid"):
        OpenWorldEvidenceMaterializer().materialize(source=source(item), resource=item, results=(observed,))


def test_bounded_page_evidence_reaches_reader_without_provider_fields_as_metadata():
    from connectors.core.contracts import ConnectorResult
    from connectors.core.provider_adaptation import BoundedCollectionReadAdapter
    from orchestrator.connector_invoker import GovernedConnectorCapabilityInvoker

    first = {"items": [{"name": "one"}], "pageDetails": {
        "count": 1, "totalCount": 2, "nextPageUrl": "https://provider.example/items?max=1&page=1"
    }}
    last = {"items": [{"name": "two"}], "pageDetails": {
        "count": 1, "totalCount": 2, "nextPageUrl": None
    }}
    adapted = BoundedCollectionReadAdapter().recover(
        payload=first, collection_key="items", request_arguments={}, probe=lambda _: last, complete=True
    )
    connector_result = ConnectorResult(
        capability="x.search", provider="p", data=adapted.payload,
        coverage_complete=adapted.observation.complete,
    )
    invocation = GovernedConnectorCapabilityInvoker._invocation_result(
        result=connector_result, connector=SimpleNamespace(provider_name="p"), provider_capability="x.search"
    )
    governed = SimpleNamespace(status=OrchestrationStatus.SUCCEEDED, provider_id="p",
                               capability_name="x.search", execution_id="e", output=invocation.output)
    item = resource()
    dataset = OpenWorldEvidenceMaterializer().materialize(source=source(item), resource=item, results=(governed,))
    assert dataset.coverage_complete is True
    assert [row.facts["name"] for row in dataset.records] == ["one", "two"]


def _probe_paths(data, *, limit=3):
    contribution = QuerySourceContribution(
        provider_id="p", capability_name="x.search", resource_type="x",
        canonical_facts=("name",), operation="search", selector_keys=(),
        selector_required=False, collection_scope="test",
    )
    observed = result(OrchestrationStatus.SUCCEEDED, {"data": data})
    fields = GovernedSchemaProbe(max_records=limit).probe(
        contribution=contribution, executor=SimpleNamespace(execute=lambda intent: observed)
    ).fields
    return {field.path for field in fields}


@pytest.mark.parametrize("key", ["sites", "unfamiliar", "items", "resource_matches", "results", "records"])
def test_discovery_and_reader_use_the_same_record_paths(key):
    data = {
        "pageDetails": {"count": 2, "nextPageUrl": None},
        key: [{"id": 1, "name": "Alpha"}, {"id": 2, "name": "Beta", "extra": True}],
        "discovery_complete": True,
    }
    paths = _probe_paths(data, limit=1)
    assert paths == {"id", "name"}
    item = resource()
    query = OpenWorldQuerySource(alias="x", resource_handle=item.resource_handle,
                                 field_paths=tuple(sorted(paths)))
    observed = result(OrchestrationStatus.SUCCEEDED, {"data": data, "coverage_complete": False})
    dataset = OpenWorldEvidenceMaterializer().materialize(
        source=query, resource=item, results=(observed,)
    )
    assert [row.facts for row in dataset.records] == [
        {"id": 1, "name": "Alpha"}, {"id": 2, "name": "Beta"}
    ]
    assert dataset.coverage_complete is False


def test_probe_preserves_collection_precedence_and_ambiguous_envelopes():
    data = {"sites": [{"name": "Alpha"}], "other": [{"code": 2}]}
    assert _probe_paths({**data, "items": [{"id": 1}]}) == {"id"}
    paths = _probe_paths(data)
    assert {"sites[].name", "other[].code"} <= paths
    assert "name" not in paths and "code" not in paths


def test_empty_collection_does_not_promote_page_metadata_to_record_fields():
    with pytest.raises(GovernedSchemaProbeError, match="no discoverable fields"):
        _probe_paths({"sites": [], "pageDetails": {"count": 0}})
