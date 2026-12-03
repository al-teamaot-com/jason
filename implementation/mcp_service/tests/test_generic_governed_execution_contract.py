import json
from types import SimpleNamespace

from jason_mcp import server


def _ticket_read(record):
    return {
        "status": "succeeded",
        "evidence": {"data": {"items": [record]}},
    }


def test_discovery_includes_active_reads_and_explicit_actions(monkeypatch):
    def capability(
        name,
        *,
        read_only,
        write_capability=False,
        action_enabled=False,
    ):
        return SimpleNamespace(
            capability_name=name,
            display_name=name,
            lifecycle_status=SimpleNamespace(value="active"),
            risk_level=SimpleNamespace(value="high" if write_capability else "low"),
            metadata={
                "read_only": "true" if read_only else "false",
                "write_capability": "true" if write_capability else "false",
                "mcp_action_enabled": "true" if action_enabled else "false",
                "resource_types": "service.ticket",
                "operation": "create" if write_capability else "search",
            },
            input_schema_reference="schema://input",
            output_schema_reference="schema://output",
            approval=SimpleNamespace(required=write_capability),
            tenant_isolation_required=True,
            client_isolation_required=True,
        )

    capabilities = SimpleNamespace(
        list_all=lambda: [
            capability(
                "service.ticket.search",
                read_only=True,
            ),
            capability(
                "service.ticket.note.create",
                read_only=False,
                write_capability=True,
                action_enabled=True,
            ),
            capability(
                "service.ticket.update.hidden",
                read_only=False,
                write_capability=True,
                action_enabled=False,
            ),
        ]
    )

    monkeypatch.setattr(
        server,
        "_runtime",
        lambda: SimpleNamespace(capabilities=capabilities),
    )

    discovered = server._discoverable_capabilities()
    names = [item["capability"] for item in discovered]

    assert names == [
        "service.ticket.note.create",
        "service.ticket.search",
    ]

    action = next(
        item
        for item in discovered
        if item["capability"] == "service.ticket.note.create"
    )

    assert action["classification"] == "action"
    assert action["write_capability"] is True
    assert action["action_enabled"] is True


def test_generic_execution_dispatches_read(monkeypatch):
    monkeypatch.setattr(
        server,
        "_discoverable_capability",
        lambda name: {
            "capability": name,
            "read_only": True,
            "action_enabled": False,
        },
    )

    captured = {}

    def execute_read_capability(*, capability, arguments):
        captured["capability"] = capability
        captured["arguments"] = arguments
        return {"status": "succeeded"}

    monkeypatch.setattr(
        server,
        "execute_read_capability",
        execute_read_capability,
    )

    result = server.execute_governed_capability(
        capability="endpoint.device.read",
        arguments={"resource_id": "example"},
    )

    assert result["status"] == "succeeded"
    assert captured == {
        "capability": "endpoint.device.read",
        "arguments": {"resource_id": "example"},
    }


def test_generic_execution_dispatches_explicit_action(monkeypatch):
    monkeypatch.setattr(
        server,
        "_discoverable_capability",
        lambda name: {
            "capability": name,
            "read_only": False,
            "action_enabled": True,
        },
    )

    captured = {}

    def governed_execute(
        *,
        capability_name,
        arguments,
        explicit_approval=False,
    ):
        captured["capability"] = capability_name
        captured["arguments"] = arguments
        captured["explicit_approval"] = explicit_approval
        return {"status": "succeeded"}

    monkeypatch.setattr(
        server,
        "_governed_execute",
        governed_execute,
    )

    result = server.execute_governed_capability(
        capability="service.ticket.note.create",
        arguments={
            "payload": {
                "ticketID": 123,
                "description": "test",
                "noteType": 3,
                "publish": 1,
            }
        },
    )

    assert result["status"] == "succeeded"
    assert captured["capability"] == "service.ticket.note.create"
    assert captured["explicit_approval"] is False


def test_generic_execution_strips_reserved_explicit_approval_for_non_datto(monkeypatch):
    monkeypatch.setattr(
        server,
        "_discoverable_capability",
        lambda name: {"capability": name, "read_only": False, "action_enabled": True},
    )
    captured = {}

    def governed_execute(*, capability_name, arguments, explicit_approval=False):
        captured.update(
            capability_name=capability_name,
            arguments=arguments,
            explicit_approval=explicit_approval,
        )
        return {"status": "succeeded"}

    monkeypatch.setattr(server, "_governed_execute", governed_execute)
    result = server.execute_governed_capability(
        capability="communication.teams.message.send",
        arguments={
            "aad_object_id": "aad-1",
            "tenant_id": "tenant-1",
            "text": "test",
            "explicit_approval": True,
        },
    )

    assert result["status"] == "succeeded"
    assert captured["arguments"] == {
        "aad_object_id": "aad-1",
        "tenant_id": "tenant-1",
        "text": "test",
    }
    assert captured["explicit_approval"] is True


def test_procurement_updates_accept_flat_mcp_arguments():
    po = server._canonicalize_governed_action_arguments(
        server.SERVICE_PURCHASE_ORDER_UPDATE,
        {"resource_id": 1066, "status": 5},
    )
    poi = server._canonicalize_governed_action_arguments(
        server.SERVICE_PURCHASE_ORDER_ITEM_UPDATE,
        {"resource_id": 83, "ticketID": 134783, "chargeID": 1424},
    )
    charge = server._canonicalize_governed_action_arguments(
        server.SERVICE_TICKET_CHARGE_UPDATE,
        {"resource_id": 1424, "ticket_id": 134783, "status": 5},
    )

    assert po == {"payload": {"id": 1066, "status": 5}}
    assert poi == {"payload": {"id": 83, "ticketID": 134783, "chargeID": 1424}}
    assert charge == {"ticketID": 134783, "payload": {"id": 1424, "status": 5}}


def test_generic_execution_rejects_unexposed_capability(monkeypatch):
    monkeypatch.setattr(
        server,
        "_discoverable_capability",
        lambda name: None,
    )

    result = server.execute_governed_capability(
        capability="service.ticket.delete",
        arguments={},
    )

    assert result == {
        "status": "rejected",
        "capability": "service.ticket.delete",
        "error_code": "capability_not_active_or_exposed",
    }


def test_status_reports_all_active_actions(monkeypatch):
    monkeypatch.setattr(
        server,
        "_active_action_capabilities",
        lambda: [
            "automation.component.execute",
            "service.ticket.note.create",
            "service.ticket.update",
        ],
    )

    result = server.jason_mcp_status()

    assert result["mode"] == "governed-read-plus-actions"
    assert result["phase"] == "governed-action-pilot"
    assert result["write_tools_enabled"] is True
    assert result["write_capabilities"] == [
        "automation.component.execute",
        "service.ticket.note.create",
        "service.ticket.update",
    ]


def test_status_reports_bounded_persisted_autonomy_work(monkeypatch, tmp_path):
    import sqlite3

    db = tmp_path / "autonomy-operational-work.sqlite3"
    connection = sqlite3.connect(db)
    connection.executescript(
        """
        CREATE TABLE autonomy_operational_work (
            ticket_id INTEGER PRIMARY KEY,
            ticket_number TEXT NOT NULL,
            title TEXT NOT NULL,
            playbook_id TEXT NOT NULL,
            source_queue TEXT NOT NULL,
            company_id INTEGER NOT NULL,
            configuration_item_id INTEGER NOT NULL,
            device_uid TEXT NOT NULL,
            hostname TEXT NOT NULL,
            phase TEXT NOT NULL,
            job_uid TEXT,
            component_uid TEXT,
            repair_attempts INTEGER NOT NULL DEFAULT 0,
            last_reason TEXT NOT NULL DEFAULT '',
            source_version TEXT,
            updated_at TEXT NOT NULL
        );
        INSERT INTO autonomy_operational_work(
            ticket_id,ticket_number,title,playbook_id,source_queue,company_id,
            configuration_item_id,device_uid,hostname,phase,last_reason,updated_at
        ) VALUES
        (101,'T1','Active ticket','vulscan','Jason',1,1,'d1','PC1',
         'vulscan_investigate','', '2026-09-29T06:00:00+00:00'),
        (102,'T2','Waiting ticket','backupiq','Jason',1,2,'d2','PC2',
         'waiting_device_access:offline','endpoint offline',
         '2026-09-29T06:01:00+00:00'),
        (103,'T3','Completed ticket','vulscan','Jason',1,3,'d3','PC3',
         'complete','done','2026-09-29T06:02:00+00:00');
        """
    )
    connection.commit()
    connection.close()

    monkeypatch.setenv("JASON_AUTONOMY_WORKER_DB", str(db))
    monkeypatch.setattr(server, "_active_action_capabilities", lambda: [])

    result = server.jason_mcp_status()
    snapshot = result["autonomy_work"]

    assert snapshot["status"] == "succeeded"
    assert snapshot["active_count"] == 1
    assert snapshot["waiting_count"] == 1
    assert [item["ticket_id"] for item in snapshot["items"]] == [101, 102]
    assert snapshot["items"][0]["playbook"] == "vulscan"
    assert snapshot["items"][1]["state"] == "WAITING"


def test_discovery_reports_requester_potential_eligibility(
    monkeypatch,
):
    monkeypatch.setattr(
        server,
        "_filter_discoverable_capabilities",
        lambda **kwargs: {
            "status": "succeeded",
            "capability_count": 2,
            "capabilities": [
                {
                    "capability": "endpoint.device.read",
                    "read_only": True,
                },
                {
                    "capability": "service.ticket.update",
                    "read_only": False,
                },
            ],
        },
    )

    monkeypatch.setattr(
        server,
        "_authenticated_identity",
        lambda: (
            "person-al",
            "aot",
            "entra-oauth-bearer",
            None,
        ),
    )

    class Authority:
        def evaluate(self, request):
            if request.capability == "endpoint.device.read":
                outcome = server.AuthorityOutcome.ALLOWED
            else:
                outcome = (
                    server.AuthorityOutcome.APPROVAL_REQUIRED
                )

            return SimpleNamespace(
                outcome=outcome,
            )

    monkeypatch.setattr(
        server,
        "_runtime",
        lambda: SimpleNamespace(
            identity_authority=Authority(),
        ),
    )

    result = server.discover_capabilities()

    read = result["capabilities"][0]
    action = result["capabilities"][1]

    assert read["permission_mode"] == "observe"
    assert read["potentially_eligible"] is True
    assert read["authority_outcome"] == "allowed"

    assert action["permission_mode"] == "execute"
    assert action["potentially_eligible"] is True
    assert action["authority_outcome"] == "approval_required"


def test_discovery_marks_denied_requester_ineligible(
    monkeypatch,
):
    monkeypatch.setattr(
        server,
        "_filter_discoverable_capabilities",
        lambda **kwargs: {
            "status": "succeeded",
            "capability_count": 1,
            "capabilities": [
                {
                    "capability": "service.ticket.update",
                    "read_only": False,
                },
            ],
        },
    )

    monkeypatch.setattr(
        server,
        "_authenticated_identity",
        lambda: (
            "person-readonly",
            "aot",
            "entra-oauth-bearer",
            None,
        ),
    )

    class Authority:
        def evaluate(self, request):
            return SimpleNamespace(
                outcome=server.AuthorityOutcome.DENIED,
            )

    monkeypatch.setattr(
        server,
        "_runtime",
        lambda: SimpleNamespace(
            identity_authority=Authority(),
        ),
    )

    result = server.discover_capabilities()

    action = result["capabilities"][0]

    assert action["permission_mode"] == "execute"
    assert action["potentially_eligible"] is False
    assert action["authority_outcome"] == "denied"


def test_ticket_update_action_result_is_verification_only():
    result = server._project_action_result(
        "service.ticket.update",
        {
            "data": {
                "id": 123,
                "providerRawObject": {
                    "sensitive": "must-not-escape",
                },
                "jasonVerification": {
                    "readbackVerified": True,
                    "ticketId": 123,
                    "verifiedFields": [
                        "status",
                        "priority",
                    ],
                },
            },
        },
    )

    assert result == {
        "raw_provider_evidence_exposed": False,
        "verification_available": True,
        "readback_verified": True,
        "ticket_id": 123,
        "verified_fields": [
            "status",
            "priority",
        ],
        "verified_fields_bounded": False,
    }

    assert "providerRawObject" not in result


def test_internal_note_action_result_omits_resource_attribution():
    result = server._project_action_result(
        "service.ticket.note.create",
        {
            "data": {
                "providerPayload": "must-not-escape",
                "jasonVerification": {
                    "readbackVerified": True,
                    "ticketNoteId": 456,
                    "creatorResourceId": 987654,
                    "impersonatorRecorded": True,
                },
            },
        },
    )

    assert result == {
        "raw_provider_evidence_exposed": False,
        "verification_available": True,
        "readback_verified": True,
        "ticket_note_id": 456,
        "impersonator_recorded": True,
    }

    assert "creatorResourceId" not in result
    assert "providerPayload" not in result


def test_datto_action_result_exposes_governed_job_uid_for_readback():
    result = server._project_action_result(
        "automation.component.execute",
        {
            "data": {
                "status": "accepted",
                "job_uid": "provider-job-123",
                "job_status": "active",
                "readback_verified": True,
                "completion_verified": False,
                "allowlist_name": "diagnostic",
                "unexpected": "must-not-escape",
            },
        },
    )

    assert result == {
        "raw_provider_evidence_exposed": False,
        "status": "accepted",
        "job_status": "active",
        "readback_verified": True,
        "completion_verified": False,
        "allowlist_name": "diagnostic",
        "job_uid": "provider-job-123",
        "job_reference_present": True,
        "job_read_arguments": {"resource_id": "provider-job-123"},
    }

    assert "unexpected" not in result


def test_unknown_action_result_fails_closed():
    result = server._project_action_result(
        "future.unknown.action",
        {
            "data": {
                "arbitrary": "must-not-escape",
            },
        },
    )

    assert result == {
        "raw_provider_evidence_exposed": False,
        "result_exposed": False,
    }


def _set_datto_action_scope(monkeypatch):
    monkeypatch.setattr(
        server,
        "_verify_managed_datto_component_target",
        lambda value: str(value).strip(),
    )
    monkeypatch.setattr(
        server,
        "_resolve_live_datto_component_name",
        lambda name: (
            "component-456",
            "Get-DNS Settings AOT Ver 06042025-1",
        ),
    )
    def resolve_uid(uid):
        if uid != "component-456":
            raise ValueError("DATTO_COMPONENT_IDENTITY_MISMATCH")
        return uid, "Get-DNS Settings AOT Ver 06042025-1"

    monkeypatch.setattr(server, "_resolve_live_datto_component_uid", resolve_uid)
    monkeypatch.delenv(
        "JASON_DATTO_COMPONENT_EXECUTION_COMPONENTS_JSON",
        raising=False,
    )
    values = {
        "JASON_DATTO_COMPONENT_EXECUTION_ALLOWLIST_NAME":
            "AOT governed diagnostic pilot",
        "JASON_DATTO_COMPONENT_EXECUTION_DEVICE_UID":
            "device-123",
        "JASON_DATTO_COMPONENT_EXECUTION_DEVICE_CLASS":
            "Desktop",
        "JASON_DATTO_COMPONENT_EXECUTION_COMPONENT_UID":
            "component-456",
        "JASON_DATTO_COMPONENT_EXECUTION_COMPONENT_NAME":
            "Get-DNS Settings AOT Ver 06042025-1",
    }
    for key, value in values.items():
        monkeypatch.setenv(key, value)


def _set_datto_multi_component_scope(monkeypatch):
    monkeypatch.setattr(
        server,
        "_verify_managed_datto_component_target",
        lambda value: str(value).strip(),
    )
    live = {
        "Get-DNS Settings AOT Ver 06042025-1": "component-456",
        "Check Datto EDR/AV Status AOT Ver 12122025-1": "component-789",
    }
    monkeypatch.setattr(
        server,
        "_resolve_live_datto_component_name",
        lambda name: (live[str(name)], str(name)),
    )
    names_by_uid = {
        uid: name
        for name, uid in live.items()
    }
    monkeypatch.setattr(
        server,
        "_resolve_live_datto_component_uid",
        lambda uid: (str(uid), names_by_uid[str(uid)]),
    )
    monkeypatch.setenv(
        "JASON_DATTO_COMPONENT_EXECUTION_ALLOWLIST_NAME",
        "AOT governed diagnostic pilot",
    )
    monkeypatch.setenv(
        "JASON_DATTO_COMPONENT_EXECUTION_DEVICE_UID",
        "device-123",
    )
    monkeypatch.setenv(
        "JASON_DATTO_COMPONENT_EXECUTION_DEVICE_CLASS",
        "Desktop",
    )
    monkeypatch.setenv(
        "JASON_DATTO_COMPONENT_EXECUTION_COMPONENTS_JSON",
        '[{"uid":"component-456","name":"Get-DNS Settings AOT Ver 06042025-1","approval_mode":"standing_safe"},'
        '{"uid":"component-789","name":"Check Datto EDR/AV Status AOT Ver 12122025-1","approval_mode":"standing_safe"},'
        '{"uid":"component-reboot","name":"Scheduled Reboot AOT Ver 12112025-1","approval_mode":"per_run"}]',
    )


def test_datto_action_canonicalizes_server_controlled_scope(
    monkeypatch,
):
    _set_datto_action_scope(monkeypatch)

    result = server._canonicalize_governed_action_arguments(
        "automation.component.execute",
        {
            "device_uid": "device-123",
            "component_uid": "component-456",
        },
    )

    assert result == {
        "allowlist_name": "AOT governed diagnostic pilot",
        "device_uid": "device-123",
        "device_class": "Desktop",
        "component_uid": "component-456",
        "component_name": "Get-DNS Settings AOT Ver 06042025-1",
        "variables": {},
    }


def test_datto_action_accepts_resource_id_and_matching_component_hints(
    monkeypatch,
):
    _set_datto_action_scope(monkeypatch)

    result = server._canonicalize_governed_action_arguments(
        "automation.component.execute",
        {
            "resource_id": "device-123",
            "component_uid": "component-456",
            "component_name":
                "Get-DNS Settings AOT Ver 06042025-1",
            "variables": None,
        },
    )

    assert result["device_uid"] == "device-123"
    assert result["device_class"] == "Desktop"
    assert result["component_uid"] == "component-456"
    assert result["component_name"] == (
        "Get-DNS Settings AOT Ver 06042025-1"
    )
    assert result["variables"] == {}


def test_datto_action_accepts_second_exact_allowlisted_component(
    monkeypatch,
):
    _set_datto_multi_component_scope(monkeypatch)

    result = server._canonicalize_governed_action_arguments(
        "automation.component.execute",
        {
            "resource_id": "device-123",
            "component_uid": "component-789",
            "component_name":
                "Check Datto EDR/AV Status AOT Ver 12122025-1",
        },
    )

    assert result["component_uid"] == "component-789"
    assert result["component_name"] == (
        "Check Datto EDR/AV Status AOT Ver 12122025-1"
    )


def test_datto_action_live_name_overrides_stale_component_uid(
    monkeypatch,
):
    _set_datto_multi_component_scope(monkeypatch)

    result = server._canonicalize_governed_action_arguments(
        "automation.component.execute",
        {
            "device_uid": "device-123",
            "component_uid": "stale-component-uid",
            "component_name":
                "Get-DNS Settings AOT Ver 06042025-1",
        },
    )

    assert result["component_uid"] == "component-456"
    assert result["component_name"] == (
        "Get-DNS Settings AOT Ver 06042025-1"
    )


def test_datto_action_uid_only_uses_live_catalog_identity(
    monkeypatch,
):
    _set_datto_multi_component_scope(monkeypatch)
    monkeypatch.setattr(
        server,
        "_resolve_live_datto_component_uid",
        lambda uid: (
            str(uid),
            "Newly Added Safe Diagnostic",
        ),
    )
    monkeypatch.setenv(
        "JASON_DATTO_COMPONENT_EXECUTION_ALLOW_UNCLASSIFIED_PER_RUN",
        "true",
    )

    result = server._canonicalize_governed_action_arguments(
        "automation.component.execute",
        {
            "device_uid": "device-123",
            "component_uid": "new-live-component",
        },
    )

    assert result["component_uid"] == "new-live-component"
    assert result["component_name"] == "Newly Added Safe Diagnostic"


def test_datto_action_uid_only_unknown_live_component_fails_closed(
    monkeypatch,
):
    _set_datto_multi_component_scope(monkeypatch)

    def reject(_uid):
        raise ValueError("DATTO_COMPONENT_IDENTITY_MISMATCH")

    monkeypatch.setattr(
        server,
        "_resolve_live_datto_component_uid",
        reject,
    )

    try:
        server._canonicalize_governed_action_arguments(
            "automation.component.execute",
            {
                "device_uid": "device-123",
                "component_uid": "stale-or-unknown-component",
            },
        )
    except ValueError as exc:
        assert str(exc) == "DATTO_COMPONENT_IDENTITY_MISMATCH"
    else:
        raise AssertionError("unknown live component UID must fail closed")


def test_datto_action_rejects_unknown_component_in_multi_scope(
    monkeypatch,
):
    _set_datto_multi_component_scope(monkeypatch)

    try:
        server._canonicalize_governed_action_arguments(
            "automation.component.execute",
            {
                "device_uid": "device-123",
                "component_uid": "component-unknown",
            },
        )
    except ValueError as exc:
        assert str(exc) == "DATTO_COMPONENT_IDENTITY_MISMATCH"
    else:
        raise AssertionError("unknown component must fail closed")


def test_datto_action_accepts_different_verified_managed_target(monkeypatch):
    _set_datto_action_scope(monkeypatch)

    result = server._canonicalize_governed_action_arguments(
        "automation.component.execute",
        {
            "device_uid": "other-managed-device",
            "component_uid": "component-456",
        },
    )

    assert result["device_uid"] == "other-managed-device"


def test_datto_action_rejects_unverified_target(monkeypatch):
    _set_datto_action_scope(monkeypatch)

    def reject(_value):
        raise ValueError("DATTO_COMPONENT_TARGET_LOOKUP_FAILED")

    monkeypatch.setattr(
        server,
        "_verify_managed_datto_component_target",
        reject,
    )

    try:
        server._canonicalize_governed_action_arguments(
            "automation.component.execute",
            {
                "device_uid": "not-managed",
                "component_uid": "component-456",
            },
        )
    except ValueError as exc:
        assert str(exc) == "DATTO_COMPONENT_TARGET_LOOKUP_FAILED"
    else:
        raise AssertionError("unverified target must fail closed")


def test_datto_action_rejects_different_component(monkeypatch):
    _set_datto_action_scope(monkeypatch)

    try:
        server._canonicalize_governed_action_arguments(
            "automation.component.execute",
            {
                "device_uid": "device-123",
                "component_uid": "wrong-component",
            },
        )
    except ValueError as exc:
        assert str(exc) == "DATTO_COMPONENT_IDENTITY_MISMATCH"
    else:
        raise AssertionError("component mismatch must fail closed")


def test_datto_action_requires_component_identity(monkeypatch):
    _set_datto_action_scope(monkeypatch)

    try:
        server._canonicalize_governed_action_arguments(
            "automation.component.execute",
            {
                "device_uid": "device-123",
            },
        )
    except ValueError as exc:
        assert str(exc) == "DATTO_COMPONENT_IDENTITY_REQUIRED"
    else:
        raise AssertionError(
            "missing component identity must fail closed"
        )




def test_ticket_work_start_builds_fixed_claim_and_exact_device_link(monkeypatch):
    calls = []
    monkeypatch.setattr(
        server,
        "_ticket_work_claim_store",
        lambda: SimpleNamespace(get=lambda ticket_id: None),
    )

    def governed_read(*, capability_name, arguments):
        calls.append((capability_name, dict(arguments)))
        if capability_name == "service.ticket.read":
            return {
                "status": "succeeded",
                "evidence": {
                    "data": {
                        "items": [
                            {
                                "id": 140629,
                                "queueID": 29682833,
                                "status": 1,
                                "companyID": 0,
                                "configurationItemID": None,
                                "issueType": None,
                                "title": "Security alert for AOT-50282",
                            }
                        ]
                    }
                },
            }
        if capability_name == "endpoint.device.search":
            return {
                "status": "succeeded",
                "evidence": {
                    "resource_matches": [
                        {
                            "resource_id": "device-uid-1",
                            "hostname": "AOT-50282",
                        }
                    ]
                },
            }
        if capability_name == "endpoint.device.read":
            return {
                "status": "succeeded",
                "evidence": {
                    "record": {
                        "resource_id": "device-uid-1",
                        "hostname": "AOT-50282",
                        "online": True,
                        "suspended": False,
                        "deleted": False,
                    }
                },
            }
        if capability_name == "service.configuration.search":
            return {
                "status": "succeeded",
                "evidence": {
                    "data": {
                        "items": [
                            {
                                "id": 1120,
                                "companyID": 0,
                                "isActive": True,
                                "referenceTitle": "AOT-50282",
                                "referenceNumber": "device-uid-1",
                            }
                        ]
                    }
                },
            }
        raise AssertionError(capability_name)

    monkeypatch.setattr(server, "_governed_read", governed_read)

    result = server._canonicalize_governed_action_arguments(
        "service.ticket.update",
        {
            "ticket_id": 140629,
            "begin_work": True,
            "work_kind": "diagnostic",
            "issue_type": "Endpoint Security",
            "sub_issue_type": "Antivirus",
        },
    )

    assert result["payload"] == {
        "id": 140629,
        "queueID": "Jason",
        "status": "In Progress",
        "billingCodeID": "Remote Support",
        "configurationItemID": 1120,
        "issueType": "Endpoint Security",
        "subIssueType": "Antivirus",
    }
    assert result["jason_policy_class"] == "ticket_work_start"
    assert result["jason_original_queue_id"] == 29682833
    assert result["jason_original_status_id"] == 1
    assert result["jason_work_kind"] == "diagnostic"
    assert [name for name, _ in calls] == [
        "service.ticket.read",
        "endpoint.device.search",
        "endpoint.device.read",
        "endpoint.device.search",
        "service.configuration.search",
    ]


def test_ticket_work_start_preserves_existing_configuration(monkeypatch):
    def governed_read(*, capability_name, arguments):
        if capability_name == "service.ticket.read":
            return _ticket_read({
                "id": 123,
                "queueID": 29682833,
                "status": 1,
                "companyID": 99,
                "configurationItemID": 456,
                "issueType": 10,
                "title": "Alert for DEVICE-123",
            })
        if capability_name == "service.configuration.read":
            return {
                "status": "succeeded",
                "evidence": {
                    "data": {
                        "item": {
                            "id": 456,
                            "companyID": 99,
                            "isActive": True,
                            "referenceTitle": "DEVICE-123",
                            "referenceNumber": "device-uid-123",
                        }
                    }
                },
            }
        if capability_name == "endpoint.device.read":
            return {
                "status": "succeeded",
                "evidence": {
                    "record": {
                        "resource_id": "device-uid-123",
                        "hostname": "DEVICE-123",
                        "online": True,
                        "suspended": False,
                        "deleted": False,
                    }
                },
            }
        raise AssertionError(capability_name)

    monkeypatch.setattr(server, "_governed_read", governed_read)
    result = server._canonicalize_governed_action_arguments(
        "service.ticket.update",
        {"ticket_id": 123, "begin_work": True, "work_kind": "diagnostic"},
    )

    assert result["payload"] == {
        "id": 123,
        "queueID": "Jason",
        "status": "In Progress",
        "billingCodeID": "Remote Support",
    }
    assert result["jason_original_queue_id"] == 29682833
    assert result["jason_original_status_id"] == 1


def test_ticket_work_start_subissue_uses_existing_issue(monkeypatch):
    def governed_read(*, capability_name, arguments):
        if capability_name == "service.ticket.read":
            return _ticket_read({
                "id": 123,
                "queueID": 29682833,
                "status": 1,
                "companyID": 99,
                "configurationItemID": 456,
                "issueType": 10,
                "title": "Generic ticket",
            })
        if capability_name == "service.configuration.read":
            return {
                "status": "succeeded",
                "evidence": {
                    "data": {
                        "item": {
                            "id": 456,
                            "companyID": 99,
                            "isActive": True,
                            "referenceTitle": "DEVICE-123",
                            "referenceNumber": "device-uid-123",
                        }
                    }
                },
            }
        if capability_name == "endpoint.device.read":
            return {
                "status": "succeeded",
                "evidence": {
                    "record": {
                        "resource_id": "device-uid-123",
                        "hostname": "DEVICE-123",
                        "online": True,
                        "suspended": False,
                        "deleted": False,
                    }
                },
            }
        raise AssertionError(capability_name)

    monkeypatch.setattr(server, "_governed_read", governed_read)
    result = server._canonicalize_governed_action_arguments(
        "service.ticket.update",
        {
            "ticket_id": 123,
            "begin_work": True,
            "work_kind": "diagnostic",
            "sub_issue_type": "Workstation",
        },
    )

    assert result["payload"]["issueType"] == 10
    assert result["payload"]["subIssueType"] == "Workstation"


def test_direct_ticket_update_existing_payload_is_canonicalized(monkeypatch):
    monkeypatch.setattr(
        server,
        "_governed_read",
        lambda **kwargs: _ticket_read({"id": 123}),
    )
    original = {"payload": {"ticketID": 123, "status": "Complete"}}

    result = server._canonicalize_governed_action_arguments(
        "service.ticket.update",
        original,
    )

    assert result == {"payload": {"id": 123, "status": "Complete"}}


def test_generic_internal_note_canonicalizes_technician_friendly_arguments():
    result = server._canonicalize_governed_action_arguments(
        "service.ticket.note.create",
        {
            "ticket_id": 123,
            "note": "Diagnostic acceptance note",
            "title": "Jason diagnostic",
        },
    )

    assert result == {
        "payload": {
            "ticketID": 123,
            "description": "Diagnostic acceptance note",
            "noteType": 3,
            "publish": 2,
            "title": "Jason diagnostic",
        }
    }


def test_product_vendor_create_canonicalizes_exact_procurement_payload():
    result = server._canonicalize_governed_action_arguments(
        "service.product.vendor.create",
        {
            "payload": {
                "productID": "29686513",
                "vendorID": 528,
                "isActive": True,
                "isDefault": True,
                "vendorCost": "879.99",
                "vendorPartNumber": " 21SBS2CB00-W11P ",
            }
        },
    )

    assert result == {
        "payload": {
            "productID": 29686513,
            "vendorID": 528,
            "isActive": True,
            "isDefault": True,
            "vendorCost": 879.99,
            "vendorPartNumber": "21SBS2CB00-W11P",
        }
    }


def test_product_vendor_create_rejects_missing_or_invalid_identity():
    for payload in (
        {"vendorID": 528},
        {"productID": 29686513},
        {"productID": 0, "vendorID": 528},
        {"productID": 29686513, "vendorID": False},
    ):
        try:
            server._canonicalize_governed_action_arguments(
                "service.product.vendor.create",
                {"payload": payload},
            )
        except ValueError as exc:
            assert "AUTOTASK_PRODUCT_VENDOR_CREATE_" in str(exc)
        else:
            raise AssertionError("invalid product/vendor identity must fail closed")


def test_product_vendor_create_rejects_unknown_fields():
    try:
        server._canonicalize_governed_action_arguments(
            "service.product.vendor.create",
            {
                "payload": {
                    "productID": 29686513,
                    "vendorID": 528,
                    "unexpected": "no",
                }
            },
        )
    except ValueError as exc:
        assert str(exc).startswith(
            "AUTOTASK_PRODUCT_VENDOR_CREATE_UNSUPPORTED_ARGUMENTS:"
        )
    else:
        raise AssertionError("unknown procurement fields must fail closed")


def test_ticket_activity_report_aggregates_durable_activity(monkeypatch, tmp_path):
    import sqlite3

    path = tmp_path / "worker.sqlite3"
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE autonomy_ticket_activity (
            activity_id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket_id INTEGER NOT NULL,
            ticket_number TEXT NOT NULL,
            title TEXT NOT NULL,
            playbook_id TEXT NOT NULL,
            source_queue TEXT NOT NULL,
            phase TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            occurred_at TEXT NOT NULL
        );
        INSERT INTO autonomy_ticket_activity(
            ticket_id,ticket_number,title,playbook_id,source_queue,phase,reason,occurred_at
        ) VALUES
        (101,'T20260928.0001','Ticket A','backupiq','Jason','claim','claimed','2026-09-29T01:00:00+00:00'),
        (101,'T20260928.0001','Ticket A','backupiq','Jason','complete','verified','2026-09-29T01:05:00+00:00'),
        (102,'T20260928.0002','Ticket B','vulscan','Jason','blocked','needs review','2026-09-29T02:00:00+00:00');
        """
    )
    connection.commit()
    connection.close()
    monkeypatch.setenv("JASON_AUTONOMY_WORKER_DB", str(path))

    result = server.jason_ticket_activity_report(
        "2026-09-29T00:00:00+00:00",
        "2026-09-29T03:00:00+00:00",
    )

    assert result["status"] == "succeeded"
    assert result["provider_independent"] is True
    assert result["ticket_count"] == 2
    by_number = {item["ticket_number"]: item for item in result["tickets"]}
    assert by_number["T20260928.0001"]["activity_events"] == 2
    assert by_number["T20260928.0001"]["last_phase"] == "complete"
    assert by_number["T20260928.0001"]["phases"] == ["claim", "complete"]
    assert by_number["T20260928.0002"]["last_reason"] == "needs review"


def test_ticket_activity_report_rejects_unbounded_or_naive_windows():
    naive = server.jason_ticket_activity_report(
        "2026-09-29T00:00:00",
        "2026-09-29T03:00:00+00:00",
    )
    assert naive["status"] == "rejected"

    too_large = server.jason_ticket_activity_report(
        "2026-08-01T00:00:00+00:00",
        "2026-09-29T03:00:00+00:00",
    )
    assert too_large["status"] == "rejected"


def test_status_surfaces_upstream_approved_production_commitments(monkeypatch, tmp_path):
    state = tmp_path / 'todo-release-state.json'
    state.write_text(
        json.dumps(
            {
                'updated_at': '2026-10-06T19:00:00+00:00',
                'items': {
                    'TODO-OPS-001': {
                        'issue_number': 951,
                        'phase': 'development_blocked',
                        'reason': 'source context blocker',
                    },
                    'TODO-OPS-007': {
                        'issue_number': 954,
                        'phase': 'waiting_development_merge',
                        'reason': '',
                    },
                },
                'summary': {
                    'approved_commitment_count': 2,
                    'outstanding_count': 2,
                    'blocked_count': 1,
                    'upstream_pending_count': 2,
                    'release_pending_count': 0,
                    'release_queue_empty_but_upstream_pending': True,
                    'phases': {
                        'development_blocked': 1,
                        'waiting_development_merge': 1,
                    },
                },
            }
        ),
        encoding='utf-8',
    )
    monkeypatch.setenv('JASON_TODO_RELEASE_STATE', str(state))
    monkeypatch.setattr(server, '_active_action_capabilities', lambda: [])
    monkeypatch.setattr(server, '_autonomous_ticket_work_snapshot', lambda: {'status': 'succeeded'})

    result = server.jason_mcp_status()
    commitments = result['production_commitments']
    assert commitments['outstanding_count'] == 2
    assert commitments['blocked_count'] == 1
    assert commitments['release_queue_empty_but_upstream_pending'] is True
    assert [item['todo_id'] for item in commitments['items']] == ['TODO-OPS-001', 'TODO-OPS-007']



def test_status_surfaces_pmv3_engineering_controller(monkeypatch, tmp_path):
    state = tmp_path / "pmv3-controller.json"
    state.write_text(
        json.dumps({
            "schema_version": "3.0",
            "started_at": "2026-10-31T17:00:00+00:00",
            "finished_at": "2026-10-31T17:02:00+00:00",
            "status": "bounded_stall",
            "reason": "recoverable_state_not_advancing",
            "teams_only_approval": True,
            "passes": [
                {
                    "pass": 1,
                    "disposition": "recoverable",
                    "progress_sha256": "abc123",
                    "unchanged_passes": 0,
                },
                {
                    "pass": 2,
                    "disposition": "recoverable",
                    "progress_sha256": "abc123",
                    "unchanged_passes": 1,
                },
            ],
            "pass_count": 2,
            "integration_queue": {
                "status": "release_locked",
                "gate_context": "pmv3-integration-gate",
                "main_sha": "2" * 40,
                "production_lkg_sha": "1" * 40,
                "release_lock_active": True,
                "release_candidate_sha": "2" * 40,
                "train_id": None,
                "train_prs": [],
                "queue_depth": 6,
                "updated_at": "2026-10-31T17:02:00+00:00",
            },
        }),
        encoding="utf-8",
    )
    monkeypatch.setenv("JASON_PMV3_ENGINEERING_STATE", str(state))
    monkeypatch.setenv("JASON_RELEASE_MANAGER_STATE_ROOT", str(tmp_path / "absent-release-state"))
    monkeypatch.setattr(server, "_active_action_capabilities", lambda: [])
    monkeypatch.setattr(server, "_autonomous_ticket_work_snapshot", lambda: {"status": "succeeded"})
    monkeypatch.setattr(server, "_production_commitment_snapshot", lambda: {"status": "succeeded"})

    result = server.jason_mcp_status()
    pmv3 = result["pmv3_engineering"]
    assert pmv3["status"] == "bounded_stall"
    assert pmv3["reason"] == "recoverable_state_not_advancing"
    assert pmv3["pass_count"] == 2
    assert pmv3["last_disposition"] == "recoverable"
    assert pmv3["last_progress_sha256"] == "abc123"
    assert pmv3["historical_teams_only_approval"] is True
    assert pmv3["teams_only_approval"] is None
    assert pmv3["release_approval_policy"]["status"] == "unknown"
    assert pmv3["integration_queue"]["status"] == "release_locked"
    assert pmv3["integration_queue"]["release_lock_active"] is True
    assert pmv3["integration_queue"]["release_candidate_sha"] == "2" * 40
    assert pmv3["integration_queue"]["queue_depth"] == 6


def test_status_pmv3_missing_state_is_truthful(monkeypatch, tmp_path):
    monkeypatch.setenv("JASON_PMV3_ENGINEERING_STATE", str(tmp_path / "missing.json"))
    result = server._pmv3_engineering_snapshot()
    assert result["status"] == "unavailable"
    assert result["reason"] == "pmv3_controller_state_missing"
    assert result["teams_only_approval"] is None



def test_status_uses_current_owner_reviewed_lkg_instead_of_old_teams_snapshot(
    monkeypatch, tmp_path,
):
    old = tmp_path / "old.json"
    old.write_text(json.dumps({
        "schema_version": "3.0", "status": "bounded_stall",
        "finished_at": "2026-11-04T12:36:49+00:00",
        "teams_only_approval": True, "passes": [],
    }))
    root = tmp_path / "release"
    readback = root / "protected-readback"
    readback.mkdir(parents=True)
    sha = "e" * 40
    state = {
        "last_known_good": {"manifest": {
            "revision": sha,
            "mobile_release_approval_mode": "owner_reviewed",
        }},
        "circuit_breaker": {
            "state": "closed", "revalidated_revision": sha,
        },
    }
    (readback / "production-control-state.json").write_text(json.dumps(state))
    from kernel import signed_owner_release_v2 as root_channel
    monkeypatch.setattr(root_channel,"read_normal_release_approval_channel",
                        lambda: "legacy_oauth_owner")
    monkeypatch.setenv("JASON_PMV3_ENGINEERING_STATE", str(old))
    monkeypatch.setenv("JASON_RELEASE_MANAGER_STATE_ROOT", str(root))
    monkeypatch.setattr(server, "_active_action_capabilities", lambda: [])
    monkeypatch.setattr(
        server, "_autonomous_ticket_work_snapshot",
        lambda: {"status": "succeeded"},
    )
    monkeypatch.setattr(
        server, "_production_commitment_snapshot",
        lambda: {"status": "succeeded"},
    )
    result = server.jason_mcp_status()
    assert result["pmv3_engineering"]["historical_teams_only_approval"] is True
    assert result["pmv3_engineering"]["teams_only_approval"] is False
    assert result["release_approval_policy"] == {
        "status": "current", "mode": "owner_reviewed",
        "teams_required": False, "revision": sha,
        "release_channel": "legacy_oauth_owner",
        "protected_lkg_mode": "owner_reviewed",
        "source": "root_custodied_deployment_policy",
    }
    assert result["pmv3_engineering"]["finished_at"] == "2026-11-04T12:36:49+00:00"

    # The live Root release channel supersedes this historical LKG label.
    # Status is diagnostic: it never grants, consumes or issues an approval.
    monkeypatch.setattr(root_channel,"read_normal_release_approval_channel",
                        lambda: "signed_teams_owner_only")
    signed = server.jason_mcp_status()
    assert signed["release_approval_policy"] == {
        "status": "current", "mode": "signed_teams_owner_only",
        "teams_required": True, "revision": sha,
        "release_channel": "signed_teams_owner_only",
        "protected_lkg_mode": "owner_reviewed",
        "source": "root_custodied_deployment_policy",
    }
    assert signed["pmv3_engineering"]["teams_only_approval"] is True
    assert signed["pmv3_engineering"]["historical_teams_only_approval"] is True

    # Missing, foreign or unreadable Root policy cannot advertise Teams-free.
    for bad in (
        lambda: "not_a_registered_release_channel",
        lambda: (_ for _ in ()).throw(PermissionError("ROOT_POLICY_CUSTODY")),
        lambda: (_ for _ in ()).throw(OSError("Root policy mount absent")),
    ):
        monkeypatch.setattr(root_channel,"read_normal_release_approval_channel",bad)
        unknown = server.jason_mcp_status()
        assert unknown["release_approval_policy"]["status"] == "unknown"
        assert unknown["release_approval_policy"]["teams_required"] is None
        assert unknown["pmv3_engineering"]["teams_only_approval"] is None

    monkeypatch.setattr(root_channel,"read_normal_release_approval_channel",
                        lambda: "signed_teams_owner_only")

    # Changed or open release/breaker evidence must never claim Teams-free.
    state["circuit_breaker"]["state"] = "open"
    (readback / "production-control-state.json").write_text(json.dumps(state))
    suspect = server.jason_mcp_status()
    assert suspect["pmv3_engineering"]["teams_only_approval"] is None
    assert suspect["release_approval_policy"]["status"] == "unknown"

    state["circuit_breaker"]["state"] = "closed"
    state["circuit_breaker"]["revalidated_revision"] = "a" * 40
    (readback / "production-control-state.json").write_text(json.dumps(state))
    suspect = server.jason_mcp_status()
    assert suspect["pmv3_engineering"]["teams_only_approval"] is None


def test_status_does_not_assume_non_teams_approval_for_other_release_modes(
    monkeypatch, tmp_path,
):
    root = tmp_path / "release"
    readback = root / "protected-readback"
    readback.mkdir(parents=True)
    sha = "b" * 40
    p = readback / "production-control-state.json"
    p.write_text(json.dumps({
        "last_known_good": {"manifest": {
            "revision": sha, "mobile_release_approval_mode": "admin_approver_separated",
        }},
        "circuit_breaker": {
            "state": "closed", "revalidated_revision": sha,
        },
    }))
    monkeypatch.setenv("JASON_RELEASE_MANAGER_STATE_ROOT", str(root))
    value = server._current_release_approval_policy_snapshot()
    assert value["status"] == "unknown"
    assert value["teams_required"] is None
    assert value["mode"] == "admin_approver_separated"
