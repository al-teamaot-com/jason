"""Financial requester policy uses the existing QuickBooks information boundary."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from orchestrator.contracts import OrchestrationMode
from orchestrator.information_authorization import InformationAction
from orchestrator.service import InvocationResult
from jason_runtime.quickbooks_reads import (
    QuickBooksInformationAuthorizingInvoker,
    load_quickbooks_requester_allowlist,
)

AL = "person-entra-bee80bdcffb04c50b453c09d4d411f5f"
LORI = "person-entra-9f9fa80fe7564fe5ace69bbd2e81d1ba"
ARNOLD = "person-entra-c2e079ac67da4dc59ada78a1ad887fe0"
UNAUTHORIZED = "person-entra-00000000000000000000000000000001"


class TracedDelegate:
    def __init__(self):
        self.calls = 0

    def invoke(self, *, request, resolution):
        self.calls += 1
        return InvocationResult(output={"source": "quickbooks"}, attempts=1)


class BindingReader:
    def __init__(self, allowed):
        self.allowed = set(allowed)

    def find_active_by_jason_identity(self, *, jason_identity_id):
        return object() if jason_identity_id in self.allowed else None


def request(principal, **overrides):
    values = dict(
        principal_id=principal, organization_id="aot", authority_allowed=True,
        authority_context_id="ctx_signed", permission_mode="observe",
        requester_kind="human", orchestration_mode=OrchestrationMode.EXECUTE,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


RESOLUTION = SimpleNamespace(
    selected_provider_id="quickbooks",
    capability_name="accounting.purchase.search",
)


def test_current_source_policy_contains_exactly_three_verified_entra_principals():
    assert load_quickbooks_requester_allowlist() == frozenset((AL, LORI, ARNOLD))


@pytest.mark.parametrize("principal", (AL, LORI, ARNOLD))
def test_allowed_and_trusted_principals_access_existing_provider_boundary(principal):
    delegate = TracedDelegate()
    gate = QuickBooksInformationAuthorizingInvoker(
        delegate=delegate, bindings=BindingReader((principal,)),
        approved_requester_principals=load_quickbooks_requester_allowlist(),
    )
    result = gate.invoke(request=request(principal), resolution=RESOLUTION)
    assert delegate.calls == 1
    assert result.information_authorization.decisions[InformationAction.RELEASE].allowed


@pytest.mark.parametrize("changes", (
    {"principal_id": UNAUTHORIZED},
    {"organization_id": "other"},
    {"authority_allowed": False},
    {"authority_context_id": ""},
    {"permission_mode": "execute"},
    {"requester_kind": "service"},
    {"orchestration_mode": None},
))
def test_finance_access_denied_before_provider_fetch(changes):
    delegate = TracedDelegate()
    gate = QuickBooksInformationAuthorizingInvoker(
        delegate=delegate, bindings=BindingReader((AL, UNAUTHORIZED)),
        approved_requester_principals=load_quickbooks_requester_allowlist(),
    )
    result = gate.invoke(request=request(AL, **changes), resolution=RESOLUTION)
    assert delegate.calls == 0
    assert result.attempts == 0
    decision = result.information_authorization.decisions[InformationAction.RELEASE]
    assert decision.allowed is False
    assert decision.reason_code == "QUICKBOOKS_FINANCIAL_REQUESTER_DENIED"


def test_missing_microsoft_binding_denied_before_provider_fetch():
    delegate = TracedDelegate()
    gate = QuickBooksInformationAuthorizingInvoker(
        delegate=delegate, bindings=BindingReader(()),
        approved_requester_principals=load_quickbooks_requester_allowlist(),
    )
    result = gate.invoke(request=request(LORI), resolution=RESOLUTION)
    assert delegate.calls == 0
    assert not result.information_authorization.decisions[InformationAction.RELEASE].allowed


@pytest.mark.parametrize("payload", (
    {"schema_version": "1.0", "allowed_principals": []},
    {"schema_version": "2.0", "allowed_principals": [AL]},
    {"schema_version": "1.0", "allowed_principals": [AL, AL]},
    {"schema_version": "1.0", "allowed_principals": ["lori@teamaot.com"]},
    {"schema_version": "1.0", "allowed_principals": [AL], "bypass": True},
    {"schema_version": "1.0", "allowed_principals": AL},
    ["person-entra-00000000000000000000000000000001"],
))
def test_invalid_access_policy_fails_closed(tmp_path: Path, payload):
    file = tmp_path / "quickbooks_requester_access.json"
    file.write_text(json.dumps(payload))
    assert load_quickbooks_requester_allowlist(file) == frozenset()


def test_missing_or_malformed_policy_fails_closed(tmp_path: Path):
    file = tmp_path / "missing.json"
    assert load_quickbooks_requester_allowlist(file) == frozenset()
    file.write_text("{not json}")
    assert load_quickbooks_requester_allowlist(file) == frozenset()


def test_no_legacy_allow_all_when_policy_missing():
    gate = QuickBooksInformationAuthorizingInvoker(
        delegate=TracedDelegate(), bindings=BindingReader((AL,)),
    )
    result = gate.invoke(request=request(AL), resolution=RESOLUTION)
    assert not result.information_authorization.decisions[InformationAction.RELEASE].allowed
    assert gate.delegate.calls == 0
