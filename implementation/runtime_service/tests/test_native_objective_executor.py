"""Reviewed native execution uses the existing registry and exact parent approval.

Disposable Root transport only. No production mutation or actual Teams delivery.
"""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from kernel.capabilities import CapabilityLifecycle, CapabilityRegistryService, InMemoryCapabilityRegistry
from kernel.execution_providers import ExecutionProviderRegistryService, InMemoryExecutionProviderRegistry
from orchestrator.service import ProviderOutcomeIndeterminate
from jason_runtime.owner_objective_capabilities import (
    ObjectiveRootInvoker, PROVIDER, register_native_objective_actions,
)

NAME = "synthetic.native.maintain"
VERSION = "2.0.0"
OTHER = "synthetic.native.verify"
PARENT = "planapproval-" + "a" * 32
FP = "f" * 64
ARGS = dict(component_id="controlled-fixture", candidate_sha="a"*40,
            rollback_sha="b"*40, scope_sha256="c"*64, manifest_sha256="d"*64,
            native_profile_sha256="e"*64)
NOW = datetime(2026, 11, 28, tzinfo=timezone.utc)


@pytest.fixture
def registered():
    caps = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    providers = ExecutionProviderRegistryService(registry=InMemoryExecutionProviderRegistry())
    register_native_objective_actions(capabilities=caps, providers=providers, now=NOW,
                                      contracts=((NAME, VERSION), (OTHER, VERSION)))
    return caps, providers


@pytest.fixture
def native(registered):
    caps, _ = registered
    request = SimpleNamespace(capability_name=NAME, capability_version=VERSION,
        requester_kind="service", permission_mode="execute", risk="critical",
        execution_id="native-step", principal_id="worker", organization_id="aot",
        client_id=None, arguments=dict(ARGS), approval_id="child",
        authority_allowed=True, authority_context_id="verified-context")
    original = SimpleNamespace(**vars(request))
    proposal = SimpleNamespace(plan_fingerprint=FP)
    signed = {"fixture": "original-signed-decision"}
    requests = SimpleNamespace(verify_proposal=lambda p: None, steps=lambda parent: (original,),
                               transport_evidence=lambda h: signed)
    repo = SimpleNamespace(accepted_decision=lambda parent: SimpleNamespace(
        status="approved", authentication_evidence_hash="fixture"))
    handler = SimpleNamespace(proposals=SimpleNamespace(require=lambda parent: proposal),
        requests=requests, service=SimpleNamespace(teams_flow=SimpleNamespace(
            approval_service=SimpleNamespace(repository=repo))))
    ledger = SimpleNamespace(evidence=lambda child: {
        "parent_approval_id": PARENT, "approved_plan_fingerprint": FP})
    calls = []
    outcome = dict(status="verified", approval_id=PARENT, plan_fingerprint=FP,
                   step_index=0, candidate_sha=ARGS["candidate_sha"],
                   scope_sha256=ARGS["scope_sha256"], manifest_sha256=ARGS["manifest_sha256"])
    class Root:
        def call(self, op, **kwargs):
            assert kwargs == dict(approval_id=PARENT, step_index=0, signed_envelope=signed)
            calls.append(op)
            return dict(outcome)
    root = Root()
    invoker = ObjectiveRootInvoker(lambda: handler, root, ledger, native_registry=caps)
    return SimpleNamespace(request=request, original=original, invoker=invoker,
        resolution=SimpleNamespace(selected_provider_id=PROVIDER), root=root,
        handler=handler, outcome=outcome, calls=calls, caps=caps)


def test_registration_is_exact_owner_approval_and_never_replaces_existing_capability(registered):
    caps, providers = registered
    cap = caps.get_current(capability_name=NAME)
    assert cap.version == VERSION
    assert cap.approval.required and cap.approval.approver_classes == ("owner",)
    assert cap.metadata["native_objective"] == "true"
    assert cap.metadata["mcp_action_enabled"] == "false"
    assert providers.get(PROVIDER).capabilities == frozenset({NAME, OTHER})
    with pytest.raises(PermissionError, match="overlaps"):
        register_native_objective_actions(capabilities=caps, providers=providers, now=NOW,
                                          contracts=((NAME,"3.0.0"),))


@pytest.mark.parametrize("contracts",[(), ((NAME, VERSION),(NAME, VERSION)), (("shell.exec","bad"),)])
def test_invalid_registration_cannot_create_an_invoker(contracts):
    caps = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    providers = ExecutionProviderRegistryService(registry=InMemoryExecutionProviderRegistry())
    with pytest.raises(PermissionError):
        register_native_objective_actions(capabilities=caps,providers=providers,now=NOW,
                                          contracts=contracts)
    assert not caps.list_all() and not providers.list_all()


def test_existing_executor_uses_exact_original_native_receipt(native):
    plan = native.invoker.prepare_execution_plan(request=native.request,resolution=native.resolution)
    assert plan.plan.resource_type == "native_objective"
    result = native.invoker.invoke_execution_plan(request=native.request,resolution=native.resolution,
                                                  prepared=plan)
    assert result.output == native.outcome
    assert native.calls == ["execute"]


def test_original_signed_root_handoff_is_not_reexecuted_or_read_back(native, monkeypatch):
    from jason_runtime.owner_objective_root_client import ObjectiveRootRequestDenied
    from jason_runtime.owner_objective_capabilities import NativeIndependentHandoffPending
    def pending(operation, **kwargs):
        native.calls.append(operation)
        raise ObjectiveRootRequestDenied("OBJECTIVE_INITIAL_SIGNED_TEAMS_ROOT_PENDING", "not_started")
    monkeypatch.setattr(native.root, "call", pending)
    plan = native.invoker.prepare_execution_plan(request=native.request, resolution=native.resolution)
    with pytest.raises(NativeIndependentHandoffPending) as caught:
        native.invoker.invoke_execution_plan(request=native.request,
            resolution=native.resolution, prepared=plan)
    assert caught.value.error_code == "NATIVE_INDEPENDENT_HANDOFF_PENDING"
    assert native.calls == ["execute"]


def test_unrelated_root_not_started_denial_keeps_prior_indeterminate_behavior(native, monkeypatch):
    from jason_runtime.owner_objective_root_client import ObjectiveRootRequestDenied
    def denied(operation, **kwargs):
        native.calls.append(operation)
        raise ObjectiveRootRequestDenied("SOME_OTHER_DENIAL", "not_started")
    monkeypatch.setattr(native.root, "call", denied)
    plan = native.invoker.prepare_execution_plan(request=native.request, resolution=native.resolution)
    with pytest.raises(ProviderOutcomeIndeterminate) as caught:
        native.invoker.invoke_execution_plan(request=native.request,
            resolution=native.resolution, prepared=plan)
    assert type(caught.value) is ProviderOutcomeIndeterminate
    assert native.calls == ["execute"]


@pytest.mark.parametrize("pending_on", ["readback", "execute"])
def test_recovered_native_claim_waits_for_independent_root_instead_of_replaying(native, monkeypatch, pending_on):
    from jason_runtime.owner_objective_root_client import ObjectiveRootRequestDenied
    from jason_runtime.owner_objective_capabilities import NativeIndependentHandoffPending
    def pending(operation, **kwargs):
        native.calls.append(operation)
        if pending_on == "execute" and operation == "readback":
            raise ObjectiveRootRequestDenied("NO_EFFECT_CONFIRMED", "not_started")
        raise ObjectiveRootRequestDenied("OBJECTIVE_INITIAL_SIGNED_TEAMS_ROOT_PENDING", "not_started")
    monkeypatch.setattr(native.root, "call", pending)
    with pytest.raises(NativeIndependentHandoffPending):
        native.invoker.readback(native.request)
    assert native.calls == (["readback"] if pending_on == "readback"
                            else ["readback", "execute"])


@pytest.mark.parametrize("field,value",[("capability_version","3.0.0"),("risk","low"),
    ("requester_kind","human"),("permission_mode","observe"),("principal_id","other"),
    ("arguments",dict(ARGS,native_profile_sha256="1"*64))])
def test_changed_request_never_reaches_root(native,field,value):
    setattr(native.request,field,value)
    with pytest.raises(PermissionError):
        native.invoker.prepare_execution_plan(request=native.request,resolution=native.resolution)
    assert not native.calls


def test_revoked_native_contract_never_falls_back_to_legacy(native):
    native.caps.set_lifecycle(capability_name=NAME,version=VERSION,
                             lifecycle_status=CapabilityLifecycle.PILOT)
    with pytest.raises((LookupError,PermissionError)):
        native.invoker.prepare_execution_plan(request=native.request,resolution=native.resolution)
    assert not native.calls


@pytest.mark.parametrize("key",["manifest_sha256","plan_fingerprint","scope_sha256"])
def test_mismatched_native_receipt_fails_indeterminate(native,key):
    plan = native.invoker.prepare_execution_plan(request=native.request,resolution=native.resolution)
    native.outcome[key] = "1"*64
    with pytest.raises(ProviderOutcomeIndeterminate):
        native.invoker.invoke_execution_plan(request=native.request,resolution=native.resolution,
                                              prepared=plan)
    assert native.calls == ["execute"]


def test_lost_root_result_reads_back_without_second_execution(native,monkeypatch):
    plan = native.invoker.prepare_execution_plan(request=native.request,resolution=native.resolution)
    original = native.root.call
    def call(op,**kwargs):
        if op=="execute":
            native.calls.append(op)
            raise TimeoutError("lost transport after native effect")
        return original(op,**kwargs)
    monkeypatch.setattr(native.root,"call",call)
    result = native.invoker.invoke_execution_plan(request=native.request,resolution=native.resolution,
                                                  prepared=plan)
    assert result.output == native.outcome
    assert native.calls == ["execute","readback"]


def test_historical_receipt_requires_consumed_exact_plan_and_never_executes(native,monkeypatch):
    import json
    plan=native.invoker.prepare_execution_plan(request=native.request,resolution=native.resolution).plan
    native.request.idempotency_key="retained-child"
    native.request.authority_allowed=False
    native.request.authority_context_id=None
    evidence=dict(parent_approval_id=PARENT,approved_plan_fingerprint=FP,
        state="consumed",request_id=native.request.execution_id,execution_id=native.request.execution_id,
        idempotency_key=native.request.idempotency_key,execution_plan_fingerprint=plan.fingerprint,
        execution_plan_json=json.dumps(plan.canonical_material()))
    monkeypatch.setattr(native.invoker.execution_ledger,"evidence",lambda _:evidence)
    assert native.invoker.historical_receipt(native.request)==native.outcome
    for key,value in (("state","reserved"),("execution_plan_fingerprint","0"*64),
                      ("idempotency_key","different")):
        old=evidence[key];evidence[key]=value
        with pytest.raises(PermissionError):
            native.invoker.historical_receipt(native.request)
        evidence[key]=old
    assert native.calls==["receipt"]


@pytest.mark.parametrize("digest", ["a"*64, None, "invalid"])
def test_historical_preexpiry_terminal_failure_requires_native_digest(native, monkeypatch, digest):
    from datetime import timedelta
    expiry = NOW+timedelta(minutes=10)
    monkeypatch.setattr(native.handler.proposals, "require", lambda _: SimpleNamespace(
        plan_fingerprint=FP, scope=SimpleNamespace(expires_at=expiry)))
    outcome = dict(native.outcome, status="verified_not_started", claim_id="b"*64,
        scope_expires_at=expiry.isoformat(), verified_at=(NOW+timedelta(seconds=5)).isoformat())
    if digest is not None:
        outcome["native_result_sha256"] = digest
    if digest == "a"*64:
        native.invoker._verify_outcome(native.request, PARENT, 0, outcome, historical=True)
    else:
        with pytest.raises(ProviderOutcomeIndeterminate):
            native.invoker._verify_outcome(native.request, PARENT, 0, outcome, historical=True)
    # An execution response can never report this historical failure as success.
    with pytest.raises(ProviderOutcomeIndeterminate):
        native.invoker._verify_outcome(native.request, PARENT, 0, outcome)
