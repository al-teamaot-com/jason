import pytest

from jason_mcp import server


DEVICE_UID = "69571572-83f7-1e33-9cdf-01717d4e74a4"
AGENT_ID = "0cf9b495-879b-4b6c-8c60-ac229e01d136"
DRMM_ALERT_UID = "bd0882e0-8700-4985-ad89-f789b865c76e"
EDR_ALERT_ID = "c3aa92e3-92af-4c8f-889a-51bafa50790f"


def result(capability, data=None, *, items=None):
    evidence = {"data": data or {}}
    if items is not None:
        evidence = {"items": items}
    return {
        "status": "succeeded",
        "capability": capability,
        "correlation_id": "corr-child",
        "evidence": evidence,
    }


def drmm_alert():
    return {
        "alertUid": DRMM_ALERT_UID,
        "timestamp": 1789720844000,
        "alertContext": {
            "@class": "endpoint_security_threat_ctx",
            "esAlertId": "15884344",
            "description": "Detected threat from Datto AV",
        },
        "alertSourceInfo": {"deviceUid": DEVICE_UID},
    }


def edr_detection(alert_id=EDR_ALERT_ID):
    return {
        "alert_id": alert_id,
        "agent_id": AGENT_ID,
        "device_id": DEVICE_UID,
        "source_type": "av",
        "signal": True,
        "event_time": "2026-09-18T08:40:41.000Z",
    }


def fake_governed_read(*, capability_name, arguments):
    if capability_name == "endpoint.security.status.read":
        return result(
            capability_name,
            {
                "resource_matches": [
                    {
                        "resource_id": DEVICE_UID,
                        "agent_id": AGENT_ID,
                        "hostname": "aot-50282",
                    }
                ]
            },
        )
    if capability_name == "endpoint.alert.search":
        return result(capability_name, items=[])
    if capability_name == "endpoint.alert.history.search":
        return result(capability_name, {"alerts": [drmm_alert()]})
    if capability_name == "endpoint.security.detection.search":
        assert arguments["agent_id"] == AGENT_ID
        return result(capability_name, {"alerts": [edr_detection()]})
    if capability_name == "endpoint.security.detection.read":
        assert arguments == {"alert_id": EDR_ALERT_ID}
        return result(
            capability_name,
            {
                "alert_id": EDR_ALERT_ID,
                "threat_status": "Quarantined",
                "quarantined": True,
            },
        )
    raise AssertionError(capability_name)


def test_numeric_drmm_threat_reference_resolves_to_exact_edr_alert(monkeypatch):
    monkeypatch.setattr(server, "_governed_read", fake_governed_read)

    result_value = server._governed_datto_threat_correlation_read(
        {
            "alert_id": "15884344",
            "resource_id": DEVICE_UID,
            "drmm_alert_uid": DRMM_ALERT_UID,
        }
    )

    assert result_value["status"] == "succeeded"
    assert result_value["evidence"]["data"]["alert_id"] == EDR_ALERT_ID
    assert result_value["correlation"] == {
        "threat_reference": "15884344",
        "drmm_alert_uid": DRMM_ALERT_UID,
        "edr_alert_id": EDR_ALERT_ID,
        "device_uid": DEVICE_UID,
        "agent_id": AGENT_ID,
        "event_delta_seconds": 3.0,
        "basis": (
            "exact_device_uid+exact_agent_id+"
            "drmm_threat_reference+event_time_window"
        ),
        "fail_closed": True,
    }


def test_correlation_fails_closed_when_two_edr_alerts_match(monkeypatch):
    def ambiguous_read(*, capability_name, arguments):
        if capability_name == "endpoint.security.detection.search":
            return result(
                capability_name,
                {
                    "alerts": [
                        edr_detection("11111111-1111-1111-1111-111111111111"),
                        edr_detection("22222222-2222-2222-2222-222222222222"),
                    ]
                },
            )
        return fake_governed_read(
            capability_name=capability_name,
            arguments=arguments,
        )

    monkeypatch.setattr(server, "_governed_read", ambiguous_read)

    result_value = server._governed_datto_threat_correlation_read(
        {
            "threat_reference": "15884344",
            "resource_id": DEVICE_UID,
        }
    )

    assert result_value["status"] == "failed"
    assert (
        result_value["error_code"]
        == "DATTO_THREAT_CORRELATION_EDR_ALERT_AMBIGUOUS"
    )


def test_uuid_alert_id_keeps_existing_direct_read_path(monkeypatch):
    captured = {}

    monkeypatch.setattr(
        server,
        "_dynamic_read_capability_allowed",
        lambda capability_name: capability_name == "endpoint.security.detection.read",
    )

    def direct_read(*, capability_name, arguments):
        captured["capability"] = capability_name
        captured["arguments"] = dict(arguments)
        return result(capability_name, {"alert_id": EDR_ALERT_ID})

    monkeypatch.setattr(server, "_governed_read", direct_read)

    result_value = server.execute_read_capability(
        capability="endpoint.security.detection.read",
        arguments={"alert_id": EDR_ALERT_ID},
    )

    assert result_value["status"] == "succeeded"
    assert captured == {
        "capability": "endpoint.security.detection.read",
        "arguments": {"alert_id": EDR_ALERT_ID},
    }


def test_alert_resolution_action_canonicalizes_exact_target():
    args = server._canonicalize_governed_action_arguments(
        "endpoint.alert.resolve",
        {
            "alert_uid": DRMM_ALERT_UID,
            "resource_id": DEVICE_UID,
        },
    )

    assert args == {
        "alert_uid": DRMM_ALERT_UID,
        "device_uid": DEVICE_UID,
    }


def test_alert_resolution_action_rejects_extra_arguments():
    try:
        server._canonicalize_governed_action_arguments(
            "endpoint.alert.resolve",
            {
                "alert_uid": DRMM_ALERT_UID,
                "device_uid": DEVICE_UID,
                "reason": "caller-controlled provider text",
            },
        )
    except ValueError as exc:
        assert "DATTO_ALERT_RESOLVE_UNSUPPORTED_ARGUMENTS" in str(exc)
    else:
        raise AssertionError("unsupported action arguments must fail closed")


def test_alert_resolution_projection_exposes_only_verified_fields():
    projected = server._project_action_result(
        "endpoint.alert.resolve",
        {
            "data": {
                "status": "verified",
                "alert_uid": DRMM_ALERT_UID,
                "device_uid": DEVICE_UID,
                "resolved": True,
                "already_resolved": False,
                "mutation_performed": True,
                "readback_verified": True,
                "provider_secret": "must-not-escape",
            }
        },
    )

    assert projected == {
        "raw_provider_evidence_exposed": False,
        "status": "verified",
        "alert_uid": DRMM_ALERT_UID,
        "device_uid": DEVICE_UID,
        "resolved": True,
        "already_resolved": False,
        "mutation_performed": True,
        "readback_verified": True,
    }


def test_edr_scan_action_canonicalizes_exact_target():
    args = server._canonicalize_governed_action_arguments(
        "endpoint.security.scan.start",
        {
            "device_uid": DEVICE_UID,
            "agent_id": AGENT_ID,
            "scan_type": "Quick",
        },
    )
    assert args == {
        "resource_id": DEVICE_UID,
        "agent_id": AGENT_ID,
        "scan_type": "quick",
    }


def test_edr_scan_action_rejects_unknown_fields():
    try:
        server._canonicalize_governed_action_arguments(
            "endpoint.security.scan.start",
            {
                "resource_id": DEVICE_UID,
                "agent_id": AGENT_ID,
                "scan_type": "quick",
                "options": {"unsafe": True},
            },
        )
    except ValueError as exc:
        assert "DATTO_EDR_SCAN_UNSUPPORTED_ARGUMENTS" in str(exc)
    else:
        raise AssertionError("scan action must reject caller-supplied provider options")


def test_edr_scan_projection_hides_provider_payload():
    projected = server._project_action_result(
        "endpoint.security.scan.start",
        {
            "data": {
                "status": "accepted",
                "resource_id": DEVICE_UID,
                "agent_id": AGENT_ID,
                "scan_type": "quick",
                "task_name": "Scan - AV Quick",
                "task_id": "task-123",
                "provider_accepted": True,
                "readback_required": True,
                "provider_raw": {"secret": "must-not-escape"},
            }
        },
    )
    assert projected == {
        "raw_provider_evidence_exposed": False,
        "status": "accepted",
        "resource_id": DEVICE_UID,
        "agent_id": AGENT_ID,
        "scan_type": "quick",
        "task_name": "Scan - AV Quick",
        "task_id": "task-123",
        "provider_accepted": True,
        "readback_required": True,
    }


def test_edr_scan_rejects_conflicting_device_alias():
    import pytest
    with pytest.raises(ValueError, match="DATTO_EDR_SCAN_RESOURCE_ID_CONFLICT"):
        server._canonicalize_governed_action_arguments(
            "endpoint.security.scan.start",
            {"resource_id": "one", "device_uid": "two", "agent_id": "agent",
             "scan_type": "full"},
        )


def _install_scoped_scan_authority(monkeypatch, tmp_path, *, grant_client="test-client",
                                  shared=False, bound_client=None, with_grant=True,
                                  assurance="entra-oauth-bearer", scoped=True,
                                  grant_approval_required=True, principal="verified-technician",
                                  org_grant=False):
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from jason_runtime.datto_edr_scan_execution import _capability_definition
    from kernel.identity_authority import (
        AuthorityGrant, IdentityAuthorityService, IdentityRecord, PermissionMode,
        InMemoryApprovalRepository, InMemoryAuthorityGrantRepository, InMemoryIdentityRepository,
    )
    capability = _capability_definition(now=datetime.now(timezone.utc), scoped=scoped)
    identities, grants, approvals = (InMemoryIdentityRepository(),
        InMemoryAuthorityGrantRepository(), InMemoryApprovalRepository())
    name = "endpoint.security.scan.start"
    identities.put(IdentityRecord(principal, "human", "aot"))
    if with_grant:
        grants.put(AuthorityGrant("scan-grant", "organization:aot" if org_grant else principal,
                                  name, "aot", grant_client,
                                  PermissionMode.EXECUTE, approval_required=grant_approval_required))
    authority = IdentityAuthorityService(identities, grants, approvals)
    calls, pending = [], []
    def execute(request):
        calls.append(request)
        return SimpleNamespace(status=SimpleNamespace(value="succeeded"),
            stage=SimpleNamespace(value="completed"), capability_name=name,
            provider_id="datto_edr_scan_execution", reason_codes=(), error_code=None,
            correlation_id=request.correlation_id, attempts=1, output={"data": {"status":"accepted"}})
    app = SimpleNamespace(capabilities=SimpleNamespace(get_current=lambda **_: capability),
                          identity_authority=authority,
                          governed_orchestrator=SimpleNamespace(execute=execute))
    if shared:
        def issue(*, request, identity, reuse_intent, request_key):
            pending.append(request)
            return {"approval_id": "disposable-scan-approval", "delivered": True}
        app.universal_approval_handler = SimpleNamespace(request_approval=issue)
    ledger = server.SQLiteGovernedExecutionLedger(str(tmp_path / "edr-approval.sqlite3"))
    ledger.initialize()
    monkeypatch.setattr(server, "_governed_execution_ledger", lambda: ledger)
    monkeypatch.setattr(server, "_runtime", lambda: app)
    monkeypatch.setattr(server, "_authenticated_write_identity", lambda: (
        principal, "aot", assurance, bound_client))
    monkeypatch.setattr(server, "_authenticated_microsoft_transport_identity",
                        lambda: ("verified-tenant", "verified-object"))
    monkeypatch.setattr(server, "_shared_teams_required", lambda app=None: shared)
    return calls, pending


def _scoped_scan_args():
    return {"jason_client_id": "test-client", "resource_id": "disposable-device",
            "agent_id": "disposable-agent", "scan_type": "full",
            "jason_remediation_review": {
                "decision": "recommend", "target_id": "disposable-device",
                "problem": "Confirm antivirus protection after an investigated alert.",
                "evidence_refs": ["corr_disposable_alert"],
                "expected_improvement": "Verify the endpoint with an exact antivirus scan.",
                "verification": "Check provider scan status and history.",
                "narrower_options": [],
            }}


def test_scoped_scan_explicit_approval_only_for_exact_technician_request(monkeypatch, tmp_path):
    calls, pending = _install_scoped_scan_authority(monkeypatch, tmp_path)
    args = _scoped_scan_args()
    blocked = server._governed_execute(capability_name="endpoint.security.scan.start", arguments=args)
    assert blocked["status"] in {"approval_required", "rejected"}
    assert calls == [] and pending == []
    accepted = server._governed_execute(capability_name="endpoint.security.scan.start",
                                        arguments=args, explicit_approval=True)
    assert accepted["status"] == "succeeded"
    assert len(calls) == 1 and calls[0].client_id == "test-client"
    assert calls[0].arguments == {"resource_id": "disposable-device",
                                  "agent_id": "disposable-agent", "scan_type": "full"}
    assert calls[0].approval_present and calls[0].approval_id


@pytest.mark.parametrize("scan_type", ["quick", "full"])
@pytest.mark.parametrize("principal", ["verified-technician", "other-aot-staff"])
def test_scoped_scan_uses_exact_session_approval_with_shared_teams_enforced(monkeypatch, tmp_path, scan_type, principal):
    calls, pending = _install_scoped_scan_authority(monkeypatch, tmp_path, shared=True, principal=principal)
    args = dict(_scoped_scan_args(), scan_type=scan_type)
    result = server._governed_execute(capability_name="endpoint.security.scan.start",
                                    arguments=args)
    assert result["status"] in {"approval_required", "rejected"}
    assert not calls and not pending
    accepted = server._governed_execute(capability_name="endpoint.security.scan.start",
                                      arguments=args, explicit_approval=True)
    assert accepted["status"] == "succeeded"
    assert len(calls) == 1 and not pending
    assert calls[0].arguments["scan_type"] == scan_type
    assert calls[0].client_id == "test-client" and calls[0].approval_present
    assert calls[0].approval_id
    assert "datto-edr-authenticated-technician-per-run-v1" in calls[0].policy_ids


@pytest.mark.parametrize("settings", [
    {"with_grant": False},
    {"grant_client": None},
    {"grant_client": "other-client"},
    {"bound_client": "other-client"},
    {"assurance": "service-token"},
    {"grant_approval_required": False},
    {"org_grant": True},
])
def test_scoped_scan_no_grant_or_cross_client_cannot_approve(monkeypatch, tmp_path, settings):
    calls, pending = _install_scoped_scan_authority(monkeypatch, tmp_path, shared=True, **settings)
    result = server._governed_execute(capability_name="endpoint.security.scan.start",
                                arguments=_scoped_scan_args(), explicit_approval=True)
    assert result["status"] == "denied"
    assert not calls and not pending


def test_legacy_edr_scan_does_not_bypass_shared_teams(monkeypatch, tmp_path):
    calls, pending = _install_scoped_scan_authority(monkeypatch, tmp_path,
                                                    grant_client=None, scoped=False, shared=True)
    args = _scoped_scan_args()
    args.pop("jason_client_id")
    result = server._governed_execute(capability_name="endpoint.security.scan.start",
                                      arguments=args, explicit_approval=True)
    assert result["status"] == "awaiting_approval"
    assert not calls and len(pending) == 1
    assert not pending[0].approval_present
