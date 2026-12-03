"""Exact same-client bounded multi-device split plan, no external writes."""
import pytest
from jason_runtime.json_vulscan_split_plan import (
    JsonVulscanSplitBoundaryError, plan_json_vulscan_split,
)
from jason_runtime.ticket_split_runtime import TicketSplitExecutor

TICKET={
    "id":123,"companyID":208,"ticketNumber":"T20261119.0001",
    "title":"Vulnerability detected by VulScan - KB5129195",
    "description":(
        "Missing KB5129195\nAffected Nodes:\n"
        "Discovery Agent PC-A (vulnerable)\n"
        "Discovery Agent PC-B (vulnerable)\n"),
    "priority":1,"issueType":23,"subIssueType":497,"ticketType":3,
}


def ci(node,id,uid,*,company=208):
    return {"status":"succeeded","evidence":{"data":{"items":[{
        "id":id,"isActive":True,"companyID":company,
        "referenceTitle":node,"referenceNumber":uid,
    }]}}}


def endpoint(node,uid,*,company=208):
    return {"status":"succeeded","evidence":{"record":{
        "resource_id":uid,"hostname":node,"companyID":company,
    }}}


def plan(*,ticket=TICKET,ci_by=None,devices=None,**overrides):
    params={
        "source_ticket":ticket,"exact_client_id":"208",
        "ci_search_by_hostname":ci_by or {
            "PC-A":ci("PC-A",10,"uid-a"),
            "PC-B":ci("PC-B",11,"uid-b"),
        },
        "endpoint_read_by_uid":devices or {
            "uid-a":endpoint("PC-A","uid-a"),
            "uid-b":endpoint("PC-B","uid-b"),
        },
    }
    params.update(overrides)
    return plan_json_vulscan_split(**params)


def test_legacy_two_node_source_parses_exact_split_payload_without_write():
    result=plan()
    assert [x.target_key for x in result.targets]==["uid-a","uid-b"]
    assert result.company_id==208
    assert result.source_ticket_id==123
    assert result.queue_id=="Jason"
    assert result.status=="New"
    assert result.targets[0].configuration_item_id==10
    assert "Original VulScan finding:" in result.targets[1].description
    assert TicketSplitExecutor.marker(
        result.source_ticket_number, result.targets[0].target_key
    ).startswith("JASON-SPLIT:T20261119.0001:")


@pytest.mark.parametrize("override",[
    {"exact_client_id":"999"},
    {"ticket":{**TICKET,"companyID":0}},
    {"ticket":{**TICKET,"description":"No nodes"}},
    {"ticket":{**TICKET,"description":
               "Affected Nodes: PC-A (risk) PC-A (same) PC-B (risk)"}},
])
def test_missing_or_duplicate_client_source_fails_closed(override):
    with pytest.raises(JsonVulscanSplitBoundaryError):
        plan(**override)


def test_wrong_company_ci_fails_closed():
    with pytest.raises(JsonVulscanSplitBoundaryError,match="CI_NOT_UNIQUE"):
        plan(ci_by={"PC-A":ci("PC-A",10,"uid-a",company=999),
                    "PC-B":ci("PC-B",11,"uid-b")})


def test_wrong_endpoint_identity_fails_closed():
    with pytest.raises(JsonVulscanSplitBoundaryError,match="ENDPOINT_SCOPE_MISMATCH"):
        plan(devices={"uid-a":endpoint("OTHER","uid-a"),
                      "uid-b":endpoint("PC-B","uid-b")})


def test_duplicate_datto_uid_is_rejected_even_with_unique_ci():
    with pytest.raises(JsonVulscanSplitBoundaryError,match="TARGET_COLLISION"):
        plan(ci_by={"PC-A":ci("PC-A",10,"uid-same"),
                    "PC-B":ci("PC-B",11,"uid-same")},
             devices={"uid-same":endpoint("PC-A","uid-same")})


def test_incomplete_ci_page_rejected_before_any_child_proposal():
    source=ci("PC-A",10,"uid-a")
    source["evidence"]["data"]["has_more"]=True
    with pytest.raises(JsonVulscanSplitBoundaryError,match="CI_PAGE_INCOMPLETE"):
        plan(ci_by={"PC-A":source,"PC-B":ci("PC-B",11,"uid-b")})


def test_json_split_source_requires_independent_target_grant_and_all_children():
    import json
    from pathlib import Path
    from autonomous_remediation.playbook_document import validate_playbook_document
    from autonomous_remediation.playbook_runtime import JsonPlaybookInterpreter
    doc=validate_playbook_document(json.loads(
        (Path(__file__).resolve().parents[3] /
         "docs/playbooks/json/migration/candidates/vulscan_multi_device_split.v1.json").read_text()))
    j=JsonPlaybookInterpreter(doc)
    assert j.instruction(step_id="source_gate",facts={}).step_id=="human_review"
    assert j.instruction(step_id="target_gate",facts={}).step_id=="human_review"
    assert j.instruction(step_id="split_ledger_gate",facts={}).step_id=="human_review"
    assert j.instruction(step_id="all_children_gate",facts={}).step_id=="human_review"
    assert j.instruction(step_id="source_completion_gate",facts={}).step_id=="human_review"
    for id,cap,arg in [
        ("create_child","service.ticket.create","trusted_exact_next_child_create_arguments"),
        ("create_lineage_note","service.ticket.note.create","trusted_exact_source_split_note_arguments"),
        ("complete_source","service.ticket.update","trusted_exact_source_completion_arguments"),
    ]:
        step=j.instruction(step_id=id,facts={arg:{"payload":{"id":123}}})
        assert step.capability==cap
        assert step.approval_required is True
        assert step.approval_classification=="modifying"


class GovernedSplitFixture:
    """Synthetic provider, exact governed port contracts, existing split store."""
    client_id="208"

    def __init__(self,tmp_path):
        import json
        from pathlib import Path
        from autonomous_remediation.playbook_document import validate_playbook_document
        from jason_runtime.json_vulscan_split_plan import ReviewedVulscanSplitScope
        from jason_runtime.ticket_split_runtime import SQLiteTicketSplitStore
        self.document=validate_playbook_document(json.loads(
            (Path(__file__).resolve().parents[3] /
            "docs/playbooks/json/migration/candidates/vulscan_multi_device_split.v1.json").read_text()))
        self.review=ReviewedVulscanSplitScope(
            client_id="208",ticket_id=123,document_fingerprint=self.document.fingerprint,
            site_uids=("site-fixture",),source_queue_ids=(100,200),allowed_assignees=(None,0),
            jason_queue_id=200,new_status_id=1,in_progress_status_id=2,complete_status_id=5,
            remote_support_billing_id=8,jason_creator_id=950)
        self.source={**TICKET,"queueID":100,"status":1,"billingCodeID":None,
                     "configurationItemID":None,"assignedResourceID":None}
        self.children={}
        self.notes=[]
        self.reads=[]
        self.writes=[]
        self.fail_at=None
        self.commit_failure=True
        self.fail_receipt=False
        self.path=tmp_path/"split.sqlite3"
        self.store=SQLiteTicketSplitStore(self.path)
        self.executor=TicketSplitExecutor(actions=self,store=self.store)

    @staticmethod
    def collection(items,limit):
        return {"status":"succeeded","evidence":{"data":{"items":items,
            "pageDetails":{"count":len(items),"requestCount":limit},
            "jasonPagination":{"itemCount":len(items),"pagesFetched":1,
             "requestedMaxRecords":limit,"requestedLimitSatisfied":False}}}}

    def execute(self,*args):
        # The two existing governed ports have different method signatures.
        # No fixture grants or fabricated approval are inserted in live state.
        if len(args)==2:
            capability,arguments=args
            self.reads.append((capability,arguments))
            if capability=="service.ticket.search":
                if "resource_id" in arguments:
                    ident=arguments["resource_id"]
                    assert arguments=={"resource_id":ident,"page_size":2}
                    record=self.source if ident==123 else self.children[ident]
                    return self.collection([dict(record)],2)
                assert arguments["company_id"]==208 and arguments["page_size"]==25
                title=arguments["filters"]["title"]
                return self.collection([dict(r) for r in self.children.values()
                                        if r["title"]==title],25)
            if capability=="service.configuration.search":
                node=arguments["name"]
                assert arguments=={"company_id":208,"name":node,"page_size":25}
                ident,uid={"PC-A":(10,"uid-a"),"PC-B":(11,"uid-b")}[node]
                return self.collection(ci(node,ident,uid)["evidence"]["data"]["items"],25)
            if capability=="endpoint.device.read":
                uid=arguments["resource_id"]
                return {"status":"succeeded","evidence":{"record":{
                    "resource_id":uid,"hostname":{"uid-a":"PC-A","uid-b":"PC-B"}[uid],
                    "siteUid":"site-fixture"}}}
            if capability=="service.ticket.notes.search":
                assert arguments=={"ticket_id":123}
                return self.collection([dict(n) for n in self.notes],25)
            raise AssertionError(capability)
        scope,capability,arguments=args
        assert scope.playbook_id==self.document.playbook_id
        assert scope.playbook_version==self.document.version
        assert set(scope.required_action_capabilities)=={
            "service.ticket.update","service.ticket.create","service.ticket.note.create"}
        payload=dict(arguments["payload"])
        self.writes.append((capability,payload))
        call=len(self.writes)
        failure=self.fail_at==call
        commit=not failure or self.commit_failure
        if capability=="service.ticket.create":
            ident=1000+len(self.children)+1
            if commit:self.children[ident]={"id":ident,**payload}
            v={"readbackVerified":True,"ticketId":ident,"verifiedFields":["companyID","title"]}
        elif capability=="service.ticket.update":
            assert payload["id"]==123
            if commit:self.source.update(payload)
            v={"readbackVerified":True,"ticketId":123,
               "verifiedFields":[k for k in payload if k!="id"]}
        elif capability=="service.ticket.note.create":
            ident=2001+len(self.notes)
            if commit:self.notes.append({"id":ident,"creatorResourceID":950,**payload})
            v={"readbackVerified":True,"ticketNoteId":ident,"creatorResourceId":950}
        else:raise AssertionError(capability)
        if failure:raise TimeoutError("synthetic response lost")
        return {"data":{"jasonVerification":v}}

    def run(self):
        from jason_runtime.json_vulscan_split_plan import execute_json_vulscan_split
        return execute_json_vulscan_split(document=self.document,review=self.review,
                                          reads=self,executor=self.executor)

    def restart(self):
        from jason_runtime.ticket_split_runtime import SQLiteTicketSplitStore
        self.store.close()
        self.store=SQLiteTicketSplitStore(self.path)
        self.executor=TicketSplitExecutor(actions=self,store=self.store)

    def close(self):
        self.store.close()


def test_json_split_full_source_claim_child_lineage_completion(tmp_path):
    c=GovernedSplitFixture(tmp_path)
    try:
        result=c.run()
        assert result["status"]=="verified" and result["terminal_step"]=="complete"
        assert result["child_ticket_ids"]==(1001,1002)
        assert [x[0] for x in c.writes]==[
            "service.ticket.update","service.ticket.create","service.ticket.create",
            "service.ticket.note.create","service.ticket.update"]
        assert c.source["status"]==5 and c.source["queueID"]==200
        assert {r["configurationItemID"] for r in c.children.values()}=={10,11}
        assert all(TicketSplitExecutor.is_split_child_description(r["description"])
                   for r in c.children.values())
        assert len(c.notes)==1 and c.notes[0]["publish"]==2
        c.restart()
        second=c.run()
        assert second["status"]=="verified" and second["reused_count"]==2
        assert len(c.writes)==5
    finally:c.close()


@pytest.mark.parametrize("lost_step",[1,2,3,4,5])
def test_json_split_recovers_every_committed_uncertain_operation_without_replay(tmp_path,lost_step):
    c=GovernedSplitFixture(tmp_path)
    try:
        c.fail_at=lost_step
        with pytest.raises(TimeoutError):c.run()
        c.restart()
        c.fail_at=None
        result=c.run()
        assert result["status"]=="verified"
        assert len(c.writes)==5 and len(c.children)==2 and len(c.notes)==1
        assert c.source["status"]==5
    finally:c.close()


@pytest.mark.parametrize("lost_step",[1,2,3,4,5])
def test_json_split_does_not_retry_unproven_effect(tmp_path,lost_step):
    from jason_runtime.ticket_split_runtime import TicketSplitError
    c=GovernedSplitFixture(tmp_path)
    try:
        c.fail_at=lost_step;c.commit_failure=False
        with pytest.raises(TimeoutError):c.run()
        c.restart();c.fail_at=None
        with pytest.raises(TicketSplitError,match="indeterminate"):
            c.run()
        assert len(c.writes)==lost_step
        assert c.source["status"]!=5
    finally:c.close()


@pytest.mark.parametrize("changed",["client","ci","description","status","duplicate_marker"])
def test_json_split_rejects_child_drift_before_source_completion(tmp_path,changed):
    c=GovernedSplitFixture(tmp_path)
    try:
        c.fail_at=3;c.commit_failure=False
        with pytest.raises(TimeoutError):c.run()
        child=c.children[1001]
        if changed=="client":child["companyID"]=999
        elif changed=="ci":child["configurationItemID"]=11
        elif changed=="description":child["description"]+=" changed"
        elif changed=="status":child["status"]=2
        else:c.children[1009]={**child,"id":1009}
        c.restart();c.fail_at=None
        with pytest.raises((RuntimeError,ValueError)):c.run()
        assert len(c.writes)==3 and c.source["status"]!=5
    finally:c.close()


def test_json_split_rejects_changed_source_and_foreign_endpoint_before_write(tmp_path):
    c=GovernedSplitFixture(tmp_path)
    try:
        original=c.execute
        def foreign(*args):
            result=original(*args)
            if len(args)==2 and args[0]=="endpoint.device.read":
                result["evidence"]["record"]["siteUid"]="other-client"
            return result
        c.execute=foreign
        with pytest.raises(JsonVulscanSplitBoundaryError,match="ENDPOINT_SCOPE"):
            c.run()
        assert c.writes==[]
        c.execute=original
        c.fail_at=2
        with pytest.raises(TimeoutError):c.run()
        c.source["description"]+="\nChanged finding"
        c.restart();c.fail_at=None
        with pytest.raises(RuntimeError,match="source plan changed"):
            c.run()
        assert len(c.writes)==2
    finally:c.close()


def test_split_child_is_not_admitted_as_a_multi_device_source():
    request=plan()
    child=TicketSplitExecutor.child_payload(request,request.targets[0])
    with pytest.raises(JsonVulscanSplitBoundaryError,match="SOURCE_TRIGGER_CHANGED"):
        plan(ticket={**TICKET,**child,"id":1001})
