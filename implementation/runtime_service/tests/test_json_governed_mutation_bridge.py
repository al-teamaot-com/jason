"""Mutation boundary source tests: actual governed reads, existing Owner gateway.

No production composition, service launch, provider write or approval change.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from autonomous_remediation.playbook_autonomy_approval import (
    PlaybookAutonomyApproval, SQLitePlaybookAutonomyApprovalStore,
)
from autonomous_remediation.playbook_document import validate_playbook_document
from autonomous_remediation.playbook_ticket_evidence import MANAGED_NOTE_TITLE
from jason_runtime.autonomy_worker_runtime import GovernedAutonomyActionPort
from jason_runtime.json_governed_mutation_bridge import (
    JsonGovernedMutationBoundaryError, SQLiteJsonMutationCheckpoint,
    build_json_mutation_plan, dispatch_json_mutation_once,
    reconcile_indeterminate_json_mutation,
)

ROOT = Path(__file__).resolve().parents[3]
DOC = ROOT / "docs/playbooks/json/migration/candidates/unsupported_triage_human_review.v1.json"
NOW = datetime.now(timezone.utc)
CLIENT = "company-777"
TARGET = "143305"
NOTE = "Verified Jason investigation note, synthetic fixture."


class CurrentGovernedReadPort:
    client_id = CLIENT

    def __init__(self):
        self.calls = []
        self.updated = False
        self.mismatch = False
        self.missing_note = False

    def execute(self, capability, arguments):
        self.calls.append((capability, dict(arguments)))
        if capability == "service.ticket.search":
            assert arguments == {"resource_id": 143305, "page_size": 2}
            current = snapshot()
            if self.updated:
                current.update(queueID=29682833, status=37)
            if self.mismatch:
                current["companyID"] = "other-client"
            return {"status": "succeeded", "evidence": {"data": {
                "items": [current]}}}
        if capability == "service.ticket.notes.search":
            assert arguments == {"ticket_id": 143305}
            return {"status": "succeeded", "evidence": {"data": {
                "items": [] if self.missing_note else [{
                    "title": MANAGED_NOTE_TITLE, "description": NOTE,
                }]}}}
        raise AssertionError("unexpected read capability")


def snapshot():
    return {"id": 143305, "companyID": CLIENT, "queueID": 101,
            "status": "In Progress", "assignedResourceID": 9001}


class SyntheticActionRequestFactory:
    def __init__(self):
        self.calls = []

    def build(self, **kwargs):
        self.calls.append(dict(kwargs))
        return SimpleNamespace(
            approval_id="synthetic-exact", correlation_id="synthetic",
            capability_name=kwargs["capability_name"],
            client_id=kwargs["client_id"],
            arguments=kwargs["arguments"],
            standing_policy=kwargs["standing_policy"],
        )


class SyntheticAutotask:
    def __init__(self, reads, *, success=True, verification=True, commit=True):
        self.reads = reads
        self.calls = []
        self.success = success
        self.verification = verification
        self.commit = commit

    def execute(self, request):
        self.calls.append(request)
        assert request.capability_name == "service.ticket.update"
        assert request.client_id == CLIENT
        assert request.arguments == {
            "payload": {"id": 143305, "queueID": "Help Desk I",
                        "status": "Human Review"}
        }
        assert request.standing_policy.playbook_version == validate_playbook_document(
            json.loads(DOC.read_text())).version
        if self.commit:
            self.reads.updated = True
        return SimpleNamespace(
            status=SimpleNamespace(value="succeeded" if self.success else "denied"),
            error_code=None if self.success else "SYNTHETIC_PROVIDER_FAILURE",
            reason_codes=(),
            output={"data": {"jasonVerification": {
                "readbackVerified": self.verification,
                "verifiedFields": ["queueID", "status"] if self.verification else [],
            }}},
        )


def build(tmp_path, *, approved=True, version=None,
          success=True, verification=True, commit=True):
    document = validate_playbook_document(json.loads(DOC.read_text()))
    version = document.version if version is None else version
    facts = {
        "client_id": CLIENT, "target_id": TARGET,
        "ticket_id": 143305, "unique_current_ticket": True,
        "company_identity_exact": True, "owned_by_jason": True,
        "current_queue": "Jason", "current_status": "In Progress",
        "source_snapshot_unchanged": True, "review_reason": "needs_human_review",
        "internal_note_readback_verified": True,
        "exact_handoff_promotion_verified": True,
    }
    plan = build_json_mutation_plan(
        document=document, run_id="synthetic-run", client_id=CLIENT,
        target_id=TARGET, step_id="handoff_update", trusted_facts=facts,
        expected_verified_fields=frozenset({"queueID", "status"}),
    )
    promotions = SQLitePlaybookAutonomyApprovalStore(tmp_path / "promotions.sqlite3")
    if approved:
        promotions.put(PlaybookAutonomyApproval(
            approval_id="synthetic-owner-never-production",
            playbook_id=document.playbook_id, playbook_version=version,
            policy_id=f"playbook-autonomy:{document.playbook_id}",
            allowed_capabilities=(plan.capability,),
            approved_by="synthetic-only",
            approved_at=NOW - timedelta(minutes=1),
            expires_at=NOW + timedelta(minutes=20),
        ))
    reads = CurrentGovernedReadPort()
    orchestrator = SyntheticAutotask(
        reads, success=success, verification=verification, commit=commit)
    factory = SyntheticActionRequestFactory()
    gateway = GovernedAutonomyActionPort(
        request_factory=factory, orchestrator=orchestrator,
        promotion_store=promotions, client_id=CLIENT)
    checkpoint = SQLiteJsonMutationCheckpoint(tmp_path / "claim.sqlite3")
    return document, plan, promotions, reads, orchestrator, factory, gateway, checkpoint


def execute(parts, **overrides):
    document, plan, _, reads, _, _, gateway, checkpoint = parts
    params = dict(
        plan=plan, document=document, checkpoint=checkpoint,
        actions=gateway, read_port=reads, source_snapshot=snapshot(),
        expected_note_body=NOTE, source_status_label="In Progress",
        review_reason="needs_human_review", owned_by_jason=True,
    )
    params.update(overrides)
    return dispatch_json_mutation_once(**params)


def close(parts):
    parts[-1].close()
    parts[2].close()


def test_verified_action_requires_both_existing_gateway_and_fresh_provider_readback(tmp_path):
    p = build(tmp_path)
    try:
        result = execute(p)
        assert result["state"] == "verified"
        assert result["provider_call_attempted"]
        assert [name for name, _ in p[3].calls] == [
            "service.ticket.search", "service.ticket.notes.search", "service.ticket.search"]
        assert len(p[4].calls) == len(p[5].calls) == 1
        assert len(p[-1].read(p[1])["evidence_sha256"]) == 64
        assert p[-1].read(p[1])["verification_step_id"] == "readback"
        assert p[-1].read(p[1])["terminal_step_id"] == "handoff_complete"
        second = execute(p)
        assert second["provider_call_attempted"] is False
        assert len(p[4].calls) == 1
    finally:
        close(p)


@pytest.mark.parametrize("approved,version", [
    (False, "1.0.0-migration.1"), (True, "1.0.0")
])
def test_missing_or_wrong_owner_promotion_never_calls_provider(tmp_path, approved, version):
    p = build(tmp_path, approved=approved, version=version)
    try:
        first = execute(p)
        assert first["state"] == "indeterminate"
        assert len(p[4].calls) == 0
        assert execute(p)["provider_call_attempted"] is False
    finally:
        close(p)


@pytest.mark.parametrize("success,verification,commit", [
    (False, True, True), (True, False, True), (True, True, False)
])
def test_failure_missing_receipt_or_missing_fresh_readback_is_never_retried(
    tmp_path, success, verification, commit,
):
    p = build(tmp_path, success=success, verification=verification, commit=commit)
    try:
        first = execute(p)
        assert first["state"] == "indeterminate"
        assert len(p[4].calls) == 1
        assert execute(p)["provider_call_attempted"] is False
        assert len(p[4].calls) == 1
    finally:
        close(p)


@pytest.mark.parametrize("variation", [
    "client", "target", "snapshot", "note", "owner", "status",
])
def test_current_read_preflight_rejects_mismatch_before_claim_or_action(tmp_path, variation):
    p = build(tmp_path)
    try:
        params = {}
        if variation == "client":
            p[3].client_id = "unbound-client"
        elif variation == "target":
            params["plan"] = replace(p[1], target_id="143306")
        elif variation == "snapshot":
            params["source_snapshot"] = {**snapshot(), "companyID": "other"}
        elif variation == "note":
            p[3].missing_note = True
        elif variation == "owner":
            params["owned_by_jason"] = False
        elif variation == "status":
            params["source_status_label"] = "Complete"
        with pytest.raises(JsonGovernedMutationBoundaryError):
            execute(p, **params)
        assert p[-1].read(p[1]) is None
        assert not p[4].calls
    finally:
        close(p)


def test_durable_preclaimed_indeterminate_write_cannot_replay_after_restart(tmp_path):
    p = build(tmp_path)
    try:
        assert p[-1].claim(p[1])[1] is True
        p[-1].close()
        reopened = SQLiteJsonMutationCheckpoint(tmp_path / "claim.sqlite3")
        try:
            result = execute(p, checkpoint=reopened)
            assert result["state"] == "indeterminate"
            assert not result["provider_call_attempted"]
            assert p[4].calls == []
        finally:
            reopened.close()
    finally:
        p[2].close()


def test_reconciliation_performs_new_authoritative_read_no_passed_boolean(tmp_path):
    p = build(tmp_path)
    try:
        p[-1].claim(p[1])
        assert reconcile_indeterminate_json_mutation(
            plan=p[1], document=p[0], checkpoint=p[-1],
            read_port=p[3]) is False
        p[3].updated = True
        assert reconcile_indeterminate_json_mutation(
            plan=p[1], document=p[0], checkpoint=p[-1],
            read_port=p[3]) is True
        assert p[-1].read(p[1])["state"] == "verified"
        assert p[-1].read(p[1])["terminal_step_id"] == "handoff_complete"
        assert p[3].calls[-1] == ("service.ticket.search", {"resource_id":143305,"page_size":2})
        assert not p[4].calls
    finally:
        close(p)


def test_wrong_tenant_provider_readback_does_not_reconcile(tmp_path):
    p = build(tmp_path)
    try:
        p[-1].claim(p[1])
        p[3].updated = True
        p[3].mismatch = True
        assert reconcile_indeterminate_json_mutation(
            plan=p[1], document=p[0], checkpoint=p[-1],
            read_port=p[3]) is False
        assert p[-1].read(p[1])["state"] == "indeterminate"
        assert p[-1].read(p[1])["terminal_step_id"] is None
    finally:
        close(p)


def test_changed_intent_under_same_run_is_denied(tmp_path):
    p = build(tmp_path)
    try:
        p[-1].claim(p[1])
        changed = replace(p[1], intent_fingerprint="0" * 64)
        with pytest.raises(JsonGovernedMutationBoundaryError, match="INTENT_SCOPE_CHANGED"):
            p[-1].claim(changed)
    finally:
        close(p)


@pytest.mark.parametrize("tamper", [
    {"arguments": {"payload": {"id": 143306, "queueID": "Help Desk I", "status": "Human Review"}}},
    {"arguments": {"payload": {"id": 143305, "queueID": "Help Desk I", "status": "Complete"}}},
    {"client_id": "other-company"},
    {"intent_fingerprint": "0" * 64},
])
def test_mutated_plan_cannot_dispatch_or_reconcile(tmp_path, tamper):
    p = build(tmp_path)
    try:
        changed = replace(p[1], **tamper)
        with pytest.raises(JsonGovernedMutationBoundaryError):
            execute(p, plan=changed)
        assert not p[4].calls and p[-1].read(p[1]) is None
        with pytest.raises(JsonGovernedMutationBoundaryError):
            reconcile_indeterminate_json_mutation(
                plan=changed, document=p[0], checkpoint=p[-1], read_port=p[3])
    finally:
        close(p)


@pytest.mark.parametrize("scope", [None, "different-client"])
def test_unbound_or_foreign_action_port_is_denied_before_claim(tmp_path, scope):
    p = build(tmp_path)
    try:
        p[-2].client_id = scope
        with pytest.raises(JsonGovernedMutationBoundaryError,
                           match="MUTATION_ACTION_PORT_CLIENT_UNBOUND"):
            execute(p)
        assert p[-1].read(p[1]) is None
        assert p[4].calls == [] and p[5].calls == []
    finally:
        close(p)


def test_client_binding_lost_by_request_factory_never_reaches_provider(tmp_path):
    p = build(tmp_path)
    original = p[5].build
    def wrong_client(**kwargs):
        request = original(**kwargs)
        request.client_id = None
        return request
    p[5].build = wrong_client
    try:
        result = execute(p)
        assert result["state"] == "indeterminate"
        assert p[5].calls[0]["client_id"] == CLIENT
        assert p[4].calls == []
        assert execute(p)["provider_call_attempted"] is False
    finally:
        close(p)


# Same persisted claim, same Central Orchestrator action port, two existing
# source note projection families. All provider responses below are synthetic.
def note_case(tmp_path, family="activity", update=False, approved=True, *,
              legacy_ticket_read=False):
    from hashlib import sha256
    from jason_runtime.json_activity_projection import plan_activity_projection
    from jason_runtime.json_gpt_insights_projection import plan_gpt_insights
    from jason_runtime.gpt_insights import InsightEvidence
    from jason_runtime.managed_ticket_notes import render_activity_chunks
    from jason_runtime.json_governed_mutation_bridge import build_projected_managed_note_plan
    from autonomous_remediation.playbook_document import validate_playbook_document as validate
    from autonomous_remediation.playbook_autonomy_approval import (
        PlaybookAutonomyApproval, SQLitePlaybookAutonomyApprovalStore,
    )
    from datetime import timedelta
    ticket = {
        "id": 321, "companyID": 777, "queueID": 100, "status": 1,
        "assignedResourceID": None, "configurationItemID": None,
        "title": "Network wifi disconnected", "description": "Internet unreliable",
        "source": 1, "ticketNumber": "T-SYNTHETIC", "lastActivityDate": "old",
    }
    rows = [
        {"phase":"claim","reason":"started","occurred_at":"2026-11-29T10:00:00Z"},
        {"phase":"waiting_device_access:diagnose","reason":"offline",
         "occurred_at":"2026-11-29T10:01:00Z"},
    ]
    title = "Jason Activity" if family == "activity" else "GPT Insights"
    oldbody = render_activity_chunks(rows[:1])[0][1] if family == "activity" else "Prior note"
    note = {"id": 40, "ticketID": 321, "creatorResourceID": 950,
            "title": title, "description": oldbody, "noteType": 3, "publish": 2}
    class ReadPort:
        client_id = "777"
        def __init__(self):
            self.ticket = dict(ticket)
            self.notes = [dict(note)] if update else []
            self.calls = []
            self.truncated = False
        def execute(self, capability, arguments):
            self.calls.append((capability,dict(arguments)))
            if capability == "service.ticket.search":
                assert arguments == {"resource_id": 321, "page_size": 2}
                items = [dict(self.ticket)]
            elif capability == "service.ticket.read":
                assert arguments in ({"ticket_id": 321}, {"ticket_id": "321"})
                items = [dict(self.ticket)]
            elif capability == "service.ticket.notes.search":
                assert arguments in ({"ticket_id": 321}, {"ticket_id": "321"})
                items = [dict(x) for x in self.notes]
            else:
                raise AssertionError("unexpected read")
            page = {"count":len(items),"requestCount":2 if capability=="service.ticket.search" else 500}
            if self.truncated and capability=="service.ticket.notes.search":
                page["nextPageUrl"]="https://synthetic.invalid/next"
            data = {"items":items,"pageDetails":page}
            if capability=="service.ticket.search":
                data["jasonPagination"]={"pagesFetched":1,"itemCount":1,
                    "requestedMaxRecords":2,"requestedLimitSatisfied":False}
            return {"status":"succeeded","evidence":{"data":data}}
    reads = ReadPort()
    response = reads.execute("service.ticket.notes.search", {"ticket_id":321})
    if family == "activity":
        identifier = "jason_activity_log"
        projection, = plan_activity_projection(ticket_id=321, client_id="777",
            exact_current_ticket=ticket, local_ticket_id=321, local_activity_rows=rows,
            governed_note_search=response, jason_creator_resource_id=950)
    else:
        identifier = "gpt_insights_tech_assist"
        evidence=InsightEvidence(category="network",ticket_number="T-SYNTHETIC",
            ticket_title=ticket["title"],device_name=None,unresolved_reason="No exact CI")
        projection=plan_gpt_insights(ticket=ticket,ticket_id=321,client_id="777",
            source_queue="Help Desk I",source_status="New",source_label="Phone",
            device_identity_verified=False,evidence=evidence,notes_response=response,
            prior_fingerprint="old" if update else None,jason_creator_id=950)
    path = ROOT/"docs/playbooks/json/migration/candidates"/(identifier+".v1.json")
    if legacy_ticket_read:
        assert family == "activity"
        path = Path(__file__).parent/"fixtures/jason_activity_log_migration_2.json"
    document=validate(json.loads(path.read_text()))
    promotion=SQLitePlaybookAutonomyApprovalStore(tmp_path/"note-promotions.sqlite3")
    if approved:
        promotion.put(PlaybookAutonomyApproval(approval_id="synthetic-never-production",
            playbook_id=identifier,playbook_version=document.version,
            policy_id=f"playbook-autonomy:{identifier}",
            allowed_capabilities=(projection.capability,),approved_by="synthetic-test",
            approved_at=NOW-timedelta(minutes=1),expires_at=NOW+timedelta(hours=1)))
    class Factory:
        def build(self,**kwargs):
            return SimpleNamespace(**kwargs)
    class Action:
        def __init__(self):
            self.calls=[]
            self.commit=True
            self.lose_response=False
            self.bad_receipt=False
            self.wrong_company_after=False
        def execute(self,request):
            self.calls.append(request)
            assert request.client_id=="777" and request.capability_name==projection.capability
            assert request.arguments==projection.arguments
            payload=request.arguments["payload"]
            created={**payload,"id":payload.get("id",41),"creatorResourceID":950}
            if self.commit:
                reads.notes=[created]
                reads.ticket["lastActivityDate"]="new"
                if self.wrong_company_after: reads.ticket["companyID"]=888
            if self.lose_response: raise TimeoutError("synthetic lost response")
            verification={"readbackVerified":True,"ticketNoteId":created["id"]}
            if update:
                verification.update(ticketId=321,ownerResourceId=950,
                    priorSha256=sha256(oldbody.encode()).hexdigest(),
                    revisedSha256=sha256(payload["description"].encode()).hexdigest())
            else:
                verification.update(creatorResourceId=950,impersonatorRecorded=False)
            if self.bad_receipt: verification["ticketNoteId"]=999
            return SimpleNamespace(status=SimpleNamespace(value="succeeded"),error_code=None,
                reason_codes=(),output={"data":{"jasonVerification":verification}})
    provider=Action()
    actions=GovernedAutonomyActionPort(request_factory=Factory(),orchestrator=provider,
                                       promotion_store=promotion,client_id="777")
    checkpoint=SQLiteJsonMutationCheckpoint(tmp_path/"note-claims.sqlite3")
    def build_plan():
        return build_projected_managed_note_plan(document=document,projection=projection,
            run_id="note-unit-1",client_id="777",target_id="321",source_snapshot=ticket,
            creator_resource_id=950,actions=actions)
    return SimpleNamespace(document=document,projection=projection,reads=reads,provider=provider,
        actions=actions,checkpoint=checkpoint,promotion=promotion,build=build_plan)


def note_execute(case, plan):
    from jason_runtime.json_governed_mutation_bridge import dispatch_projected_managed_note_once
    return dispatch_projected_managed_note_once(plan=plan,document=case.document,
        checkpoint=case.checkpoint,actions=case.actions,read_port=case.reads)


def note_reconcile(case,plan):
    from jason_runtime.json_governed_mutation_bridge import reconcile_projected_managed_note
    return reconcile_projected_managed_note(plan=plan,document=case.document,
        checkpoint=case.checkpoint,read_port=case.reads)


def note_close(case):
    case.checkpoint.close()
    case.promotion.close()


@pytest.mark.parametrize("family",["activity","insights"])
@pytest.mark.parametrize("update",[False,True])
def test_shared_note_family_executes_exact_json_plan_once(tmp_path,family,update):
    c=note_case(tmp_path,family,update)
    try:
        p=c.build()
        assert p.step_id==("update_note" if update else "create_note")
        assert p.capability==c.projection.capability
        assert p.arguments==c.projection.arguments
        assert note_execute(c,p)=={"state":"verified","provider_call_attempted":True}
        assert c.checkpoint.read(p)["state"]=="verified"
        assert c.checkpoint.read(p)["verification_step_id"]=="verify_note"
        assert c.checkpoint.read(p)["terminal_step_id"]==(
            "verified_complete" if family=="activity" else "verified")
        assert c.reads.calls[-1]==("service.ticket.notes.search",{"ticket_id":"321"})
        assert len(c.provider.calls)==1
        assert note_execute(c,p)=={"state":"verified","provider_call_attempted":False}
        assert len(c.provider.calls)==1
        assert len(c.reads.notes)==1 and c.reads.notes[0]["description"]==p.arguments["payload"]["description"]
    finally:note_close(c)


@pytest.mark.parametrize("family",["activity","insights"])
def test_shared_note_missing_promotion_never_claims_or_calls_provider(tmp_path,family):
    c=note_case(tmp_path,family,approved=False)
    try:
        with pytest.raises(Exception,match="lacks exact durable owner promotion"):c.build()
        assert c.provider.calls==[]
        assert c.checkpoint.db.execute("SELECT count(*) FROM json_mutation_checkpoints").fetchone()[0]==0
    finally:note_close(c)


@pytest.mark.parametrize("failure",["foreign_port","changed_ticket","foreign_note","external_note",
                                   "prior_body","duplicate","truncated","missing_note"])
def test_managed_note_preflight_denies_before_claim(tmp_path,failure):
    c=note_case(tmp_path,update=True)
    try:
        p=c.build()
        if failure=="foreign_port":c.reads.client_id="888"
        elif failure=="changed_ticket":c.reads.ticket["status"]=5
        elif failure=="foreign_note":c.reads.notes[0]["creatorResourceID"]=888
        elif failure=="external_note":c.reads.notes[0]["publish"]=1
        elif failure=="prior_body":c.reads.notes[0]["description"]="externally edited"
        elif failure=="duplicate":c.reads.notes.append(dict(c.reads.notes[0],id=42))
        elif failure=="truncated":c.reads.truncated=True
        elif failure=="missing_note":c.reads.notes=[]
        with pytest.raises(JsonGovernedMutationBoundaryError):note_execute(c,p)
        assert c.provider.calls==[] and c.checkpoint.read(p) is None
    finally:note_close(c)


@pytest.mark.parametrize("failure",["lost_response","bad_receipt","no_commit","foreign_after"])
def test_managed_note_recovery_never_replays_provider_write(tmp_path,failure):
    c=note_case(tmp_path,update=True)
    try:
        p=c.build()
        if failure=="lost_response":c.provider.lose_response=True
        elif failure=="bad_receipt":c.provider.bad_receipt=True
        elif failure=="no_commit":c.provider.commit=False
        elif failure=="foreign_after":c.provider.wrong_company_after=True
        assert note_execute(c,p)["state"]=="indeterminate"
        c.checkpoint.close()
        c.checkpoint=SQLiteJsonMutationCheckpoint(tmp_path/"note-claims.sqlite3")
        assert note_execute(c,p)=={"state":"indeterminate","provider_call_attempted":False}
        expected=failure in {"lost_response","bad_receipt"}
        assert note_reconcile(c,p) is expected
        assert c.checkpoint.read(p)["state"]==("verified" if expected else "indeterminate")
        assert c.checkpoint.read(p)["terminal_step_id"]==("verified_complete" if expected else None)
        assert len(c.provider.calls)==1
    finally:note_close(c)


def test_managed_note_plan_binding_tamper_denied_before_reads(tmp_path):
    from dataclasses import replace
    c=note_case(tmp_path,update=True)
    try:
        p=c.build(); before=len(c.reads.calls)
        changed=replace(p,evidence_binding={**p.evidence_binding,"creator_resource_id":999})
        with pytest.raises(JsonGovernedMutationBoundaryError,match="NOTE_INTENT_FINGERPRINT_CHANGED"):
            note_execute(c,changed)
        assert c.checkpoint.read(p) is None and c.provider.calls==[]
        assert len(c.reads.calls)==before
    finally:note_close(c)


@pytest.mark.parametrize("changed",["selector","verification_type","gate","fallback"])
def test_reviewed_verification_graph_must_be_exact_before_any_provider_read(tmp_path, changed):
    from hashlib import sha256
    from jason_runtime.json_governed_mutation_bridge import _canonical
    p=build(tmp_path)
    try:
        doc=json.loads(p[0].canonical_json)
        steps={s["id"]:s for s in doc["steps"]}
        if changed=="selector":
            steps["readback"]["arguments"]["page_size"]=100
        elif changed=="verification_type":
            steps["readback"]["type"]="diagnostic"
        elif changed=="gate":
            steps["readback_gate"]["branches"][0]["when"]["fact"]="invented_verified_fact"
        elif changed=="fallback":
            steps["readback_gate"]["default"]="handoff_complete"
        document=validate_playbook_document(doc)
        plan=replace(p[1],document_fingerprint=document.fingerprint)
        intent={"run_id":plan.run_id,"client_id":plan.client_id,"target_id":plan.target_id,
                "source_fingerprint":document.fingerprint,"step_id":plan.step_id,
                "capability":plan.capability,"arguments":dict(plan.arguments),
                "approval_classification":plan.approval_classification,
                "required_readback_fields":sorted(plan.expected_verified_fields)}
        plan=replace(plan,intent_fingerprint=sha256(_canonical(intent).encode()).hexdigest())
        with pytest.raises(JsonGovernedMutationBoundaryError, match="MUTATION_VERIFICATION_"):
            execute(p,document=document,plan=plan)
        assert p[3].calls==[] and p[4].calls==[]
        assert p[-1].read(plan) is None
    finally:close(p)


def test_exact_search_readback_rejects_incomplete_page(tmp_path):
    p=build(tmp_path)
    try:
        original=p[3].execute
        def truncated(capability, arguments):
            r=original(capability,arguments)
            if capability=="service.ticket.search" and p[3].updated:
                r["evidence"]["data"]["jasonPagination"]={
                    "pagesFetched":1,"itemCount":1,"requestedMaxRecords":2,
                    "requestedLimitSatisfied":True}
            return r
        p[3].execute=truncated
        result=execute(p)
        assert result["state"]=="indeterminate"
        assert p[-1].read(p[1])["terminal_step_id"] is None
        assert reconcile_indeterminate_json_mutation(
            plan=p[1],document=p[0],checkpoint=p[-1],read_port=p[3]) is False
        assert len(p[4].calls)==1
    finally:close(p)


def test_historical_verified_checkpoint_migration_does_not_invent_terminal_or_replay(tmp_path):
    import sqlite3
    p=build(tmp_path)
    try:
        assert execute(p)["state"]=="verified"
        p[-1].close()
        with sqlite3.connect(tmp_path/"claim.sqlite3") as db:
            db.execute("ALTER TABLE json_mutation_checkpoints DROP COLUMN verification_step_id")
            db.execute("ALTER TABLE json_mutation_checkpoints DROP COLUMN terminal_step_id")
        reopened=SQLiteJsonMutationCheckpoint(tmp_path/"claim.sqlite3")
        try:
            old=reopened.read(p[1])
            assert old["state"]=="verified"
            assert old["verification_step_id"] is None and old["terminal_step_id"] is None
            assert execute(p,checkpoint=reopened)["provider_call_attempted"] is False
            assert len(p[4].calls)==1
        finally:reopened.close()
    finally:p[2].close()


def test_verified_terminal_is_persisted_with_exact_claim_on_restart(tmp_path):
    p=build(tmp_path)
    try:
        assert execute(p)["state"]=="verified"
        receipt=p[-1].read(p[1])
        p[-1].close()
        reopened=SQLiteJsonMutationCheckpoint(tmp_path/"claim.sqlite3")
        try:
            assert reopened.read(p[1])==receipt
            assert receipt["verification_step_id"]=="readback"
            assert receipt["terminal_step_id"]=="handoff_complete"
            assert execute(p,checkpoint=reopened)["provider_call_attempted"] is False
            assert len(p[4].calls)==1
        finally:reopened.close()
    finally:p[2].close()


def activity_batch_case(tmp_path, rows=9):
    from hashlib import sha256
    from jason_runtime.autonomy_worker_runtime import SQLiteOperationalWorkStore, OperationalWork
    from jason_runtime.json_activity_projection import execute_activity_projection_batch
    c = note_case(tmp_path, "activity", approved=False)
    c.promotion.put(PlaybookAutonomyApproval(
        approval_id="synthetic-batch-only", playbook_id=c.document.playbook_id,
        playbook_version=c.document.version,
        policy_id="playbook-autonomy:jason_activity_log",
        allowed_capabilities=("service.ticket.note.create", "service.ticket.note.update"),
        approved_by="synthetic-owner", approved_at=NOW-timedelta(minutes=1),
        expires_at=NOW+timedelta(hours=1)))
    c.work_store = SQLiteOperationalWorkStore(tmp_path/"existing-work.sqlite3")
    c.work = OperationalWork(ticket_id=321, ticket_number="T-SYNTHETIC",
        title=c.reads.ticket["title"], playbook_id="datto_edr_av", source_queue="Jason",
        company_id=777, configuration_item_id=1, device_uid="fixture-uid",
        hostname="fixture-host", phase="claim")
    def append(index, chars=2100):
        c.work = replace(c.work, phase="diagnose", last_reason=f"{index}: " + "x"*chars,
                         updated_at=(NOW+timedelta(seconds=index)).isoformat())
        c.work_store.put(c.work)
    for i in range(rows):
        append(i)
    c.append = append
    def provider_execute(request):
        c.provider.calls.append(request)
        assert request.client_id == "777"
        cap = request.capability_name
        payload = dict(request.arguments["payload"])
        assert cap in {"service.ticket.note.create", "service.ticket.note.update"}
        assert payload["ticketID"] == 321 and payload["noteType"] == 3 and payload["publish"] == 2
        old = next((x for x in c.reads.notes if x["title"] == payload["title"]), None)
        if cap.endswith(".create"):
            assert old is None
            note_id = max([40] + [x["id"] for x in c.reads.notes]) + 1
            receipt = {"readbackVerified": True, "ticketNoteId": note_id,
                       "creatorResourceId": 950, "impersonatorRecorded": False}
        else:
            assert old is not None and payload["id"] == old["id"]
            assert payload["description"].startswith(old["description"])
            note_id = old["id"]
            receipt = {"readbackVerified": True, "ticketNoteId": note_id,
                       "ticketId":321, "ownerResourceId":950,
                       "priorSha256":sha256(old["description"].encode()).hexdigest(),
                       "revisedSha256":sha256(payload["description"].encode()).hexdigest()}
        if c.provider.commit:
            c.reads.notes = [x for x in c.reads.notes if x["id"] != note_id] + [
                {**payload, "id":note_id, "creatorResourceID":950}]
            c.reads.ticket["lastActivityDate"] = f"write-{len(c.provider.calls)}"
        if c.provider.lose_response:
            raise TimeoutError("synthetic provider response lost")
        return SimpleNamespace(status=SimpleNamespace(value="succeeded"), error_code=None,
            reason_codes=(), output={"data":{"jasonVerification":receipt}})
    c.provider.execute = provider_execute
    def execute(**kw):
        return execute_activity_projection_batch(document=c.document, client_id="777",
            ticket_id=321, work_store=c.work_store, read_port=c.reads, actions=c.actions,
            checkpoint=c.checkpoint, jason_creator_resource_id=950, **kw)
    c.execute_batch = execute
    return c


def close_activity_batch(c):
    c.work_store._connection.close()
    note_close(c)


def test_activity_rollover_from_actual_persisted_worker_rows_restarts_and_appends(tmp_path):
    from jason_runtime.managed_ticket_notes import render_activity_chunks
    c = activity_batch_case(tmp_path)
    try:
        expected = dict(render_activity_chunks(c.work_store.ticket_activity(321)))
        assert len(expected) == 3
        first = c.execute_batch(max_actions=1)
        assert first.status == "more_chunks_due" and first.verified_writes == 1
        c.checkpoint.close()
        c.checkpoint=SQLiteJsonMutationCheckpoint(tmp_path/"note-claims.sqlite3")
        second = c.execute_batch()
        assert second.status == "verified" and second.verified_writes == 2
        assert {n["title"]:n["description"] for n in c.reads.notes} == expected
        assert len(c.provider.calls) == 3
        assert c.execute_batch().verified_writes == 0
        assert len(c.provider.calls) == 3
        c.append(20,chars=20)
        after = c.execute_batch()
        assert after.status == "verified" and after.verified_writes == 1
        assert c.provider.calls[-1].capability_name == "service.ticket.note.update"
        assert {n["title"]:n["description"] for n in c.reads.notes} == dict(
            render_activity_chunks(c.work_store.ticket_activity(321)))
        assert len(c.checkpoint.latest_activity_note_receipts(
            client_id="777",target_id="321")) == 3
        assert c.checkpoint.db.execute("SELECT count(*) FROM json_mutation_checkpoints "
            "WHERE pending_note_intent_json IS NOT NULL").fetchone()[0] == 0
    finally: close_activity_batch(c)


@pytest.mark.parametrize("committed", [True, False])
def test_activity_batch_recovers_pending_exact_intent_before_new_source(tmp_path, committed):
    c=activity_batch_case(tmp_path)
    try:
        c.provider.commit=committed
        c.provider.lose_response=True
        result=c.execute_batch()
        assert result.status=="indeterminate" and len(c.provider.calls)==1
        pending=c.checkpoint.pending_managed_note(document=c.document,client_id="777",target_id="321")
        assert pending is not None
        # Appended activity must not let the next run bypass the uncertain write.
        c.append(20,chars=20)
        c.checkpoint.close()
        c.checkpoint=SQLiteJsonMutationCheckpoint(tmp_path/"note-claims.sqlite3")
        assert c.checkpoint.pending_managed_note(
            document=c.document,client_id="777",target_id="321")==pending
        c.provider.commit=True
        c.provider.lose_response=False
        resumed=c.execute_batch()
        assert resumed.status==("verified" if committed else "indeterminate")
        assert resumed.recovered_writes==int(committed)
        assert len(c.provider.calls)==(3 if committed else 1)
    finally:close_activity_batch(c)


def test_activity_batch_denies_foreign_work_and_verified_note_drift(tmp_path):
    c=activity_batch_case(tmp_path,rows=4)
    try:
        c.work_store.put(replace(c.work,company_id=999))
        with pytest.raises(RuntimeError,match="LOCAL_WORK_SCOPE_CHANGED"):
            c.execute_batch()
        assert c.provider.calls==[]
        c.work_store.put(c.work)
        with pytest.raises(RuntimeError,match="HISTORICAL_CLIENT_SCOPE_UNVERIFIED"):
            c.execute_batch()
        assert c.provider.calls==[]
    finally:close_activity_batch(c)


def test_activity_batch_does_not_overwrite_verified_note_drift(tmp_path):
    c=activity_batch_case(tmp_path,rows=4)
    try:
        assert c.execute_batch().status=="verified"
        before=len(c.provider.calls)
        c.reads.notes[0]["description"]=c.reads.notes[0]["description"][:30]
        c.append(20,chars=20)
        with pytest.raises(RuntimeError,match="VERIFIED_NOTE_CHANGED"):
            c.execute_batch()
        assert len(c.provider.calls)==before
    finally:close_activity_batch(c)


def test_activity_batch_changed_source_during_initial_read_never_writes(tmp_path):
    c=activity_batch_case(tmp_path,rows=4)
    try:
        original=c.reads.execute
        changed=False
        def execute(cap,args):
            nonlocal changed
            response=original(cap,args)
            if not changed:
                changed=True
                c.append(20,chars=20)
            return response
        c.reads.execute=execute
        assert c.execute_batch().status=="source_changed"
        assert c.provider.calls==[]
    finally:close_activity_batch(c)


def test_unresolved_note_claim_cannot_be_bypassed_by_new_run_id(tmp_path):
    c=note_case(tmp_path,"activity")
    try:
        p=c.build()
        assert c.checkpoint.claim(p)==("indeterminate",True)
        alternative=replace(p,run_id="different-source-material")
        with pytest.raises(JsonGovernedMutationBoundaryError,match="PRIOR_TARGET_ACTION_UNRESOLVED"):
            c.checkpoint.claim(alternative)
        assert c.provider.calls==[]
    finally:note_close(c)


def test_activity_history_upgrade_preserves_unknown_historical_company_without_guess(tmp_path):
    import sqlite3
    from jason_runtime.autonomy_worker_runtime import SQLiteOperationalWorkStore
    c=activity_batch_case(tmp_path,rows=3)
    try:
        path=c.work_store.path
        original=c.work_store.ticket_activity(321)
        c.work_store.close()
        with sqlite3.connect(path) as db:
            db.execute("ALTER TABLE autonomy_ticket_activity DROP COLUMN company_id")
        c.work_store=SQLiteOperationalWorkStore(path)
        assert c.work_store.ticket_activity(321)==original
        with pytest.raises(RuntimeError,match="HISTORICAL_CLIENT_SCOPE_UNVERIFIED"):
            c.execute_batch()
        assert c.provider.calls==[]
    finally:close_activity_batch(c)


def test_activity_upgrade_accepts_only_independently_existing_historical_prefix(tmp_path):
    import sqlite3
    from jason_runtime.autonomy_worker_runtime import SQLiteOperationalWorkStore
    from jason_runtime.managed_ticket_notes import render_activity_chunks
    c=activity_batch_case(tmp_path,rows=4)
    try:
        path=c.work_store.path
        original=c.work_store.ticket_activity(321)
        chunks=render_activity_chunks(original)
        c.work_store.close()
        with sqlite3.connect(path) as db:
            db.execute("ALTER TABLE autonomy_ticket_activity DROP COLUMN company_id")
        c.work_store=SQLiteOperationalWorkStore(path)
        for i,(title,body) in enumerate(chunks,41):
            c.reads.notes.append({"id":i,"ticketID":321,"title":title,
                "description":body,"creatorResourceID":950,"noteType":3,"publish":2})
        assert c.execute_batch().status=="verified"
        assert c.provider.calls==[]
        c.append(20,chars=20)
        assert c.execute_batch().status=="verified"
        assert len(c.provider.calls)==1
        assert c.provider.calls[0].capability_name=="service.ticket.note.update"
        assert {n["title"]:n["description"] for n in c.reads.notes}==dict(
            render_activity_chunks(c.work_store.ticket_activity(321)))
        # No retroactive client assignment was performed.
        assert sum(r["company_id"] is None for r in
            c.work_store.activity_projection_source(321,company_id=777))==len(original)
    finally:close_activity_batch(c)


def rebind_note_intent(plan, binding):
    """Construct altered persisted material to test independent contract checks."""
    from jason_runtime.json_governed_mutation_bridge import _digest
    changed = replace(plan, evidence_binding=binding)
    material = {
        "run_id": changed.run_id, "client_id": changed.client_id,
        "target_id": changed.target_id, "source_fingerprint": changed.document_fingerprint,
        "step_id": changed.step_id, "capability": changed.capability,
        "arguments": dict(changed.arguments),
        "approval_classification": changed.approval_classification,
        "required_readback_fields": sorted(changed.expected_verified_fields),
        "evidence_binding": dict(binding),
    }
    return replace(changed, intent_fingerprint=_digest(material))


def test_activity_successor_persists_exact_search_selector_through_restart(tmp_path):
    c = note_case(tmp_path)
    try:
        p = c.build()
        assert c.document.version == "1.0.0-migration.3"
        selector = {"step_id":"read_ticket", "capability":"service.ticket.search",
                    "arguments":{"resource_id":321,"page_size":2}}
        assert p.evidence_binding["ticket_read"] == selector
        c.provider.lose_response = True
        assert note_execute(c, p)["state"] == "indeterminate"
        c.checkpoint.close()
        c.checkpoint = SQLiteJsonMutationCheckpoint(tmp_path/"note-claims.sqlite3")
        restored = c.checkpoint.pending_managed_note(
            document=c.document, client_id="777", target_id="321")
        assert restored == p and restored.evidence_binding["ticket_read"] == selector
        assert note_reconcile(c, restored)
        assert all(cap != "service.ticket.read" for cap, _ in c.reads.calls)
        assert len([1 for cap, args in c.reads.calls if cap == "service.ticket.search"
                    and args == selector["arguments"]]) == 2
        assert len(c.provider.calls) == 1
    finally:
        note_close(c)


def test_historical_activity_document_and_unbound_receipt_keep_original_read(tmp_path):
    c = note_case(tmp_path, legacy_ticket_read=True)
    try:
        assert c.document.fingerprint == "84755d1fc0bccc58ca34dd27dcb536ebd47d03a6d0aee95a2c8bb40137dccdb6"
        p = c.build()
        historical = {k:v for k,v in p.evidence_binding.items() if k != "ticket_read"}
        p = rebind_note_intent(p, historical)
        c.provider.lose_response = True
        assert note_execute(c, p)["state"] == "indeterminate"
        c.checkpoint.close()
        c.checkpoint = SQLiteJsonMutationCheckpoint(tmp_path/"note-claims.sqlite3")
        restored = c.checkpoint.pending_managed_note(
            document=c.document, client_id="777", target_id="321")
        assert restored == p and "ticket_read" not in restored.evidence_binding
        assert note_reconcile(c, restored)
        assert any(cap == "service.ticket.read" for cap, _ in c.reads.calls)
        assert all(cap != "service.ticket.search" for cap, _ in c.reads.calls)
        assert len(c.provider.calls) == 1
    finally:
        note_close(c)


@pytest.mark.parametrize("change", ["missing", "capability", "target", "page_size"])
def test_note_selector_tampering_denies_before_dispatch_and_recovery_reads(tmp_path, change):
    c = note_case(tmp_path)
    try:
        p = c.build()
        binding = json.loads(json.dumps(p.evidence_binding))
        if change == "missing": del binding["ticket_read"]
        elif change == "capability": binding["ticket_read"]["capability"] = "service.ticket.read"
        elif change == "target": binding["ticket_read"]["arguments"]["resource_id"] = 999
        else: binding["ticket_read"]["arguments"]["page_size"] = 100
        changed = rebind_note_intent(p, binding)
        before = list(c.reads.calls)
        with pytest.raises(JsonGovernedMutationBoundaryError, match="TICKET_SELECTOR_BINDING_CHANGED"):
            note_execute(c, changed)
        with pytest.raises(JsonGovernedMutationBoundaryError, match="TICKET_SELECTOR_BINDING_CHANGED"):
            note_reconcile(c, changed)
        assert c.reads.calls == before and c.provider.calls == []
        assert c.checkpoint.read(p) is None
    finally:
        note_close(c)


@pytest.mark.parametrize("failure", ["missing", "duplicate", "foreign", "pagination", "truncated"])
def test_activity_ticket_search_requires_exact_complete_provider_evidence(tmp_path, failure):
    c = note_case(tmp_path)
    try:
        p = c.build()
        original = c.reads.execute
        def changed(cap, args):
            response = original(cap, args)
            if cap == "service.ticket.search":
                data = response["evidence"]["data"]
                if failure == "missing": data["items"] = []
                elif failure == "duplicate": data["items"].append(dict(data["items"][0]))
                elif failure == "foreign": data["items"][0]["companyID"] = 888
                elif failure == "pagination": del data["jasonPagination"]
                else: data["pageDetails"]["nextPageUrl"] = "https://synthetic.invalid/next"
            return response
        c.reads.execute = changed
        with pytest.raises(JsonGovernedMutationBoundaryError):
            note_execute(c, p)
        assert c.provider.calls == [] and c.checkpoint.read(p) is None
    finally:
        note_close(c)
