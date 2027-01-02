from types import SimpleNamespace

import pytest

from orchestrator.provider_read_parity_diagnostic import (
    BoundReadPort,
    ReadParityDiagnosticError,
    compare_governed_read_visibility,
)


class Registry:
    def __init__(self, metadata=None):
        self.metadata = metadata if metadata is not None else {
            "read_only": "true", "provider_neutral": "true"
        }

    def get_current(self, *, capability_name):
        assert capability_name == "service.contract.read"
        return SimpleNamespace(metadata=self.metadata, lifecycle_status=SimpleNamespace(value="active"))


def result(status="succeeded", item=None, evidence=None, provider="autotask"):
    if evidence is None and status == "succeeded":
        evidence = {"data": {"item": item}}
    return {"status": status, "capability": "service.contract.read", "provider": provider,
            "error_code": None, "evidence": evidence}


def run(positive=None, negative=None, **overrides):
    calls = []

    def reader(which, response):
        def read(capability, arguments):
            calls.append((which, capability, dict(arguments)))
            return response
        return read

    options = dict(
        authorized=BoundReadPort("owner", reader("owner", positive or result(item={"id": 4, "companyID": 3, "private": "secret"}))),
        restricted=BoundReadPort("staff", reader("staff", negative or result(status="denied", evidence={}))),
        capability_name="service.contract.read", provider_id="autotask",
        arguments={"company_id": 3, "resource_id": 4}, expected_record_id=4,
        capability_registry=Registry(),
    )
    options.update(overrides)
    return compare_governed_read_visibility(**options), calls


def test_denied_comparison_is_bounded_non_disclosing_and_not_activation_proof():
    outcome, calls = run()
    assert outcome == {"authorized_observation": "record_observed", "restricted_observation": "denied",
                       "permission_parity": "not_proven"}
    assert calls == [("owner", "service.contract.read", {"company_id": 3, "resource_id": 4}),
                     ("staff", "service.contract.read", {"company_id": 3, "resource_id": 4})]
    assert "secret" not in repr(outcome)


def test_empty_is_not_misclassified_as_denial():
    outcome, _ = run(negative=result(item=None))
    assert outcome["restricted_observation"] == "not_observed_in_bounded_result"
    assert outcome["permission_parity"] == "not_proven"


def test_visible_record_is_reported_without_releasing_content():
    outcome, _ = run(negative=result(item={"id": 4, "companyID": 3, "private": "other secret"}))
    assert outcome["restricted_observation"] == "record_visible"
    assert "secret" not in repr(outcome)


def test_provider_error_does_not_prove_denial():
    outcome, _ = run(negative={**result(status="failed", evidence={}), "error_code": "CAPABILITY_INVOCATION_FAILED"})
    assert outcome["restricted_observation"] == "inconclusive"


@pytest.mark.parametrize("positive", [result(item=None), result(item={"id": 5}),
                                      result(status="denied", evidence={}), result(item={"id": 4}, provider="other")])
def test_unproven_positive_never_establishes_parity(positive):
    with pytest.raises(ReadParityDiagnosticError):
        run(positive=positive)


def test_denial_with_evidence_is_not_reported():
    with pytest.raises(ReadParityDiagnosticError, match="denial_contains_evidence"):
        run(negative=result(status="denied", evidence={"data": {"item": {"id": 4}}}))


def test_must_use_distinct_bound_requesters():
    port = BoundReadPort("same", lambda *_: result(item={"id": 4}))
    with pytest.raises(ReadParityDiagnosticError, match="distinct_bound_requesters_required"):
        run(authorized=port, restricted=port)


@pytest.mark.parametrize("args", [{}, {"resource_id": 4, "ticket_id": 7}, {"company_id": 3},
                                   {"resource_id": 4, "page_size": 21}, {"resource_id": 4, "filters": {}},
                                   {"ticket_id": 7}, {"resource_id": True}])
def test_unbounded_or_invalid_scopes_are_rejected(args):
    with pytest.raises(ReadParityDiagnosticError):
        run(arguments=args)


def test_mismatched_record_and_write_capabilities_are_rejected():
    with pytest.raises(ReadParityDiagnosticError, match="expected_record_scope_mismatch"):
        run(expected_record_id=5)
    with pytest.raises(ReadParityDiagnosticError, match="read_capability_not_verified"):
        run(capability_registry=Registry({"read_only": "false", "provider_neutral": "true"}))


def test_provider_exception_does_not_leak_text():
    def fail(*_):
        raise RuntimeError("private provider response")
    with pytest.raises(ReadParityDiagnosticError) as exc:
        run(authorized=BoundReadPort("owner", fail))
    assert "private" not in str(exc.value)


def test_time_entry_search_does_not_treat_missing_entry_as_denial():
    class TicketRegistry(Registry):
        def get_current(self, *, capability_name):
            assert capability_name == "service.ticket.time.entry.search"
            return SimpleNamespace(metadata=self.metadata, lifecycle_status=SimpleNamespace(value="active"))

    def ticket_result(items):
        return {"status": "succeeded", "capability": "service.ticket.time.entry.search",
                "provider": "autotask", "error_code": None, "evidence": {"data": {"items": items}}}

    outcome = compare_governed_read_visibility(
        authorized=BoundReadPort("owner", lambda *_: ticket_result([{"id": 91, "ticketID": 7, "internalNotes": "private"}])),
        restricted=BoundReadPort("staff", lambda *_: ticket_result([{"id": 92, "ticketID": 7}])),
        capability_name="service.ticket.time.entry.search", provider_id="autotask",
        arguments={"company_id": 3, "ticket_id": 7, "page_size": 5}, expected_record_id=91,
        capability_registry=TicketRegistry(),
    )
    assert outcome["restricted_observation"] == "not_observed_in_bounded_result"
    assert outcome["permission_parity"] == "not_proven"
    assert "private" not in repr(outcome)


def test_inactive_capability_rejected_without_reads():
    class InactiveRegistry(Registry):
        def get_current(self, **kwargs):
            return SimpleNamespace(metadata=self.metadata, lifecycle_status=SimpleNamespace(value="retired"))

    with pytest.raises(ReadParityDiagnosticError, match="read_capability_not_verified"):
        run(capability_registry=InactiveRegistry())
