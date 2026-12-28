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


def test_schema_probe_accepts_real_success_enum_and_rejects_denial():
    contribution = QuerySourceContribution(provider_id="p", capability_name="x.search", resource_type="x",
        canonical_facts=("name",), operation="search", selector_keys=(), selector_required=False, collection_scope="test")
    probe = GovernedSchemaProbe()
    execute = lambda status: SimpleNamespace(execute=lambda intent: result(status))
    found = probe.probe(contribution=contribution, executor=execute(OrchestrationStatus.SUCCEEDED))
    assert "name" in {field.path for field in found.fields}
    with pytest.raises(GovernedSchemaProbeError, match="did not succeed"):
        probe.probe(contribution=contribution, executor=execute(OrchestrationStatus.DENIED))
