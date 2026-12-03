"""Pure multi-device VulScan child plan, reusing existing split runtime.

The source ticket's exact company, active CI and DRMM UID/hostname are checked
for every node. No provider action or mutation authority is created.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from typing import Any, Mapping
import re

from .autonomy_worker_runtime import OperationalAutonomyMaintenance
from .ticket_split_runtime import TicketSplitRequest, TicketSplitTarget, TicketSplitExecutor


class JsonVulscanSplitBoundaryError(RuntimeError):
    pass


def plan_json_vulscan_split(
    *,
    source_ticket: Mapping[str, Any],
    exact_client_id: str,
    ci_search_by_hostname: Mapping[str, Mapping[str, Any]],
    endpoint_read_by_uid: Mapping[str, Mapping[str, Any]],
    approved_site_uids: frozenset[str] | None = None,
) -> TicketSplitRequest:
    try:
        ticket_id = int(source_ticket["id"])
        company_id = int(source_ticket["companyID"])
        priority = int(source_ticket.get("priority") or 1)
    except (TypeError,ValueError,KeyError) as exc:
        raise JsonVulscanSplitBoundaryError("VULSCAN_SPLIT_SOURCE_IDENTITY_INCOMPLETE") from exc
    number = str(source_ticket.get("ticketNumber") or "").strip()
    title = str(source_ticket.get("title") or "").strip()
    description = str(source_ticket.get("description") or "").strip()
    if (ticket_id <= 0 or company_id <= 0 or
        str(company_id) != exact_client_id or not number or
        not title or not description):
        raise JsonVulscanSplitBoundaryError("VULSCAN_SPLIT_TICKET_SCOPE_CHANGED")
    if ("vulnerability detected by vulscan" not in title.casefold()
            or TicketSplitExecutor.is_split_child_description(description)):
        raise JsonVulscanSplitBoundaryError("VULSCAN_SPLIT_SOURCE_TRIGGER_CHANGED")
    nodes = OperationalAutonomyMaintenance._vulscan_affected_nodes(source_ticket)
    if not 2 <= len(nodes) <= 40:
        raise JsonVulscanSplitBoundaryError("VULSCAN_SPLIT_TARGET_COUNT_INVALID")
    # Deployed source parser deduplicates; a duplicate in original VulScan
    # evidence is not permission to silently lose/overwrite a target.
    source_material = re.search(
        r"Affected Nodes:\s*(.+)", description, re.IGNORECASE | re.DOTALL)
    raw = re.findall(
        r"(?:Discovery Agent\s+)?([A-Za-z0-9_.-]+)\s*\([^)]*\)",
        source_material.group(1) if source_material else "",
        re.IGNORECASE,
    )
    if len(raw) != len(nodes) or len({x.casefold() for x in raw}) != len(raw):
        raise JsonVulscanSplitBoundaryError("VULSCAN_SPLIT_DUPLICATE_NODE_IDENTITY")
    targets=[]
    used_ci=set()
    used_uid=set()
    for node in nodes:
        source=ci_search_by_hostname.get(node)
        if not isinstance(source, Mapping) or source.get("status") != "succeeded":
            raise JsonVulscanSplitBoundaryError("VULSCAN_SPLIT_CI_READ_FAILED")
        evidence=source.get("evidence")
        data=evidence.get("data") if isinstance(evidence,Mapping) else None
        items=data.get("items") if isinstance(data,Mapping) else None
        if (not isinstance(items,list) or
            data.get("has_more") or data.get("next_cursor") or data.get("nextCursor") or
            (data.get("total_count") is not None and
             int(data["total_count"]) > len(items))):
            raise JsonVulscanSplitBoundaryError("VULSCAN_SPLIT_CI_PAGE_INCOMPLETE")
        matches=[ci for ci in items
                 if isinstance(ci,Mapping) and
                 ci.get("isActive") is True and
                 str(ci.get("companyID"))==exact_client_id and
                 str(ci.get("rmmDeviceAuditHostname") or
                     ci.get("referenceTitle") or "").casefold()==node.casefold() and
                 str(ci.get("referenceNumber") or "").strip()]
        if len(matches)!=1:
            raise JsonVulscanSplitBoundaryError("VULSCAN_SPLIT_CI_NOT_UNIQUE")
        ci=matches[0]
        try: ci_id=int(ci["id"])
        except (ValueError,TypeError,KeyError) as exc:
            raise JsonVulscanSplitBoundaryError("VULSCAN_SPLIT_CI_ID_INVALID") from exc
        uid=str(ci.get("referenceNumber") or "").strip()
        if ci_id<=0 or not uid or ci_id in used_ci or uid.casefold() in used_uid:
            raise JsonVulscanSplitBoundaryError("VULSCAN_SPLIT_TARGET_COLLISION")
        used_ci.add(ci_id);used_uid.add(uid.casefold())
        endpoint_result=endpoint_read_by_uid.get(uid)
        if (not isinstance(endpoint_result,Mapping) or
            endpoint_result.get("status")!="succeeded"):
            raise JsonVulscanSplitBoundaryError("VULSCAN_SPLIT_ENDPOINT_READ_FAILED")
        out=endpoint_result.get("evidence")
        endpoint=out.get("record") if isinstance(out,Mapping) else None
        if not isinstance(endpoint,Mapping):
            raise JsonVulscanSplitBoundaryError("VULSCAN_SPLIT_ENDPOINT_SCOPE_MISMATCH")
        endpoint_uid=str(endpoint.get("resource_id") or endpoint.get("uid")
                         or endpoint.get("deviceUid") or "")
        endpoint_name=str(endpoint.get("hostname") or endpoint.get("hostName")
                          or endpoint.get("name") or "")
        site_uid=str(endpoint.get("siteUid") or endpoint.get("site_uid") or "")
        company=endpoint.get("companyID")
        same_client=(str(company)==exact_client_id if approved_site_uids is None else
                     site_uid in approved_site_uids and
                     (company is None or str(company)==exact_client_id))
        if endpoint_uid!=uid or endpoint_name.casefold()!=node.casefold() or not same_client:
            raise JsonVulscanSplitBoundaryError("VULSCAN_SPLIT_ENDPOINT_SCOPE_MISMATCH")
        targets.append(TicketSplitTarget(
            target_key=uid,
            title=f"{title} - {node}",
            description=(f"Target device: {node}\nTarget Datto UID: {uid}\n\n"
                         f"Original VulScan finding:\n{description}"),
            configuration_item_id=ci_id,
        ))
    return TicketSplitRequest(
        source_ticket_id=ticket_id,
        source_ticket_number=number,
        company_id=company_id,
        queue_id="Jason",
        priority=priority,
        status="New",
        issue_type=(
            int(source_ticket["issueType"])
            if source_ticket.get("issueType") else None),
        sub_issue_type=(
            int(source_ticket["subIssueType"])
            if source_ticket.get("subIssueType") else None),
        ticket_type=(
            int(source_ticket["ticketType"])
            if source_ticket.get("ticketType") else None),
        targets=tuple(targets),
    )


@dataclass(frozen=True)
class ReviewedVulscanSplitScope:
    """Server-owned exact selection and independently verified tenant picklists.

    This is not an approval, a capability grant, or an input accepted from a
    chat caller. The existing action and Observe ports enforce actual authority.
    """
    client_id: str
    ticket_id: int
    document_fingerprint: str
    site_uids: tuple[str, ...]
    source_queue_ids: tuple[int, ...]
    allowed_assignees: tuple[int | None, ...]
    jason_queue_id: int
    new_status_id: int
    in_progress_status_id: int
    complete_status_id: int
    remote_support_billing_id: int
    jason_creator_id: int

    def __post_init__(self):
        if (type(self.site_uids) is not tuple or type(self.source_queue_ids) is not tuple
                or type(self.allowed_assignees) is not tuple
                or not 1 <= len(self.site_uids) <= 100
                or not 1 <= len(self.source_queue_ids) <= 100
                or not 1 <= len(self.allowed_assignees) <= 100):
            raise JsonVulscanSplitBoundaryError("VULSCAN_SPLIT_REVIEWED_SCOPE_INVALID")
        numbers=(self.ticket_id,self.jason_queue_id,self.new_status_id,
                 self.in_progress_status_id,self.complete_status_id,
                 self.remote_support_billing_id,self.jason_creator_id,
                 *self.source_queue_ids)
        if (not isinstance(self.client_id,str) or
                re.fullmatch(r"[1-9][0-9]{0,18}",self.client_id) is None
                or not isinstance(self.document_fingerprint,str)
                or re.fullmatch(r"[a-f0-9]{64}",self.document_fingerprint) is None
                or any(type(n) is not int or n<1 for n in numbers)
                or not all(isinstance(x,str) and x.strip()==x and 0<len(x)<=128 for x in self.site_uids)
                or len(set(self.site_uids))!=len(self.site_uids)
                or len(set(self.source_queue_ids))!=len(self.source_queue_ids)
                or self.jason_queue_id not in self.source_queue_ids
                or len({self.new_status_id,self.in_progress_status_id,self.complete_status_id})!=3
                or not self.allowed_assignees
                or any(x is not None and (type(x) is not int or x<0) for x in self.allowed_assignees)):
            raise JsonVulscanSplitBoundaryError("VULSCAN_SPLIT_REVIEWED_SCOPE_INVALID")


def _split_collection(response, limit):
    from .json_governed_mutation_bridge import _note_records
    items = _note_records(response)
    data = response["evidence"]["data"]
    page, pagination = data.get("pageDetails"), data.get("jasonPagination")
    if not (isinstance(page, Mapping) and isinstance(pagination, Mapping)
            and page.get("count") == len(items) and page.get("requestCount") == limit
            and pagination.get("itemCount") == len(items)
            and pagination.get("requestedMaxRecords") == limit
            and pagination.get("requestedLimitSatisfied") is False and len(items) < limit):
        raise JsonVulscanSplitBoundaryError("VULSCAN_SPLIT_COLLECTION_INCOMPLETE")
    return items


def observe_exact_split_child(*, request, target, read):
    """One exact same-client/CI/payload/lineage verifier shared by split and holds."""
    from autonomous_remediation.playbook_ticket_evidence import exact_ticket_search_record
    payload = TicketSplitExecutor.child_payload(request, target)
    marker = TicketSplitExecutor.marker(request.source_ticket_number, target.target_key)
    args = {"company_id": request.company_id, "filters": {"title": payload["title"]}, "page_size": 25}
    records = _split_collection(read("find_existing_child", "service.ticket.search", args,
                                    {"child_title": payload["title"]}), 25)
    if not all(str(r.get("companyID")) == str(request.company_id) and r.get("title") == payload["title"]
               for r in records):
        raise JsonVulscanSplitBoundaryError("VULSCAN_SPLIT_CHILD_SEARCH_SCOPE_CHANGED")
    matches = [r for r in records if f"Split marker: {marker}" in str(r.get("description") or "")]
    if len(matches) > 1:
        raise JsonVulscanSplitBoundaryError("VULSCAN_SPLIT_CHILD_MARKER_AMBIGUOUS")
    if not matches:
        return None
    ident = matches[0].get("id")
    if type(ident) is not int or ident < 1 or ident == request.source_ticket_id:
        raise JsonVulscanSplitBoundaryError("VULSCAN_SPLIT_CHILD_ID_INVALID")
    exact = exact_ticket_search_record(
        read("verify_child", "service.ticket.search", {"resource_id": ident, "page_size": 2},
             {"created_child_ticket_id": ident}), ticket_id=ident, client_id=str(request.company_id))
    if not (all(k in exact and exact[k] == v for k, v in payload.items())
            and TicketSplitExecutor.is_split_child_description(exact["description"])):
        raise JsonVulscanSplitBoundaryError("VULSCAN_SPLIT_CHILD_READBACK_CHANGED")
    return ident


def execute_json_vulscan_split(*, document, review: ReviewedVulscanSplitScope,
                               reads, executor: TicketSplitExecutor, selection_binding=None):
    """Execute the declared composite through the existing split executor.

    All target facts originate in the exact governed provider reads. The
    executor owns the single durable source plan and per-operation claims.
    No new service, scheduler, provider access, or approval is introduced.
    """
    from autonomous_remediation.playbook_document import validate_playbook_document
    from autonomous_remediation.playbook_runtime import JsonPlaybookInterpreter
    from autonomous_remediation.playbook_ticket_evidence import exact_ticket_search_record
    from .autonomy_worker_runtime import PlaybookScope
    from .json_governed_mutation_bridge import _note_records

    read_caps={"service.ticket.search","service.configuration.search",
               "endpoint.device.read","service.ticket.notes.search"}
    write_caps={"service.ticket.create","service.ticket.note.create","service.ticket.update"}
    if (type(review) is not ReviewedVulscanSplitScope
            or not isinstance(executor,TicketSplitExecutor)
            or document.playbook_id!="vulscan_multi_device_split"
            or document.fingerprint!=review.document_fingerprint
            or validate_playbook_document(document.payload).fingerprint!=document.fingerprint
            or document.autonomy_activation!="shadow"
            or document.payload.get("scope",{}).get("direct_provider_access") is not False
            or document.payload.get("scope",{}).get("must_reuse_existing_ticket_split_runtime") is not True
            or set(document.capabilities)!=read_caps|write_caps
            or getattr(reads,"client_id",None)!=review.client_id
            or getattr(executor.actions,"client_id",None)!=review.client_id):
        raise JsonVulscanSplitBoundaryError("VULSCAN_SPLIT_EXACT_SCOPE_REQUIRED")
    scope=PlaybookScope(document.playbook_id,document.version,
                        f"playbook-autonomy:{document.playbook_id}",tuple(sorted(write_caps)))
    engine=JsonPlaybookInterpreter(document)
    ticket_id=review.ticket_id
    client=review.client_id
    facts={"ticket_id":ticket_id,"target_id":str(ticket_id),"client_id":client,
           "company_id":int(client)}
    def need(ok,reason):
        if not ok:raise JsonVulscanSplitBoundaryError(reason)
    def edge(step,next_step):
        need(engine.next_step(step)==next_step,"VULSCAN_SPLIT_GRAPH_CHANGED")
    def gate(step,name,value,next_step):
        need(engine.next_step(step,facts={})=="human_review" and
             engine.next_step(step,facts={name:value})==next_step,
             "VULSCAN_SPLIT_GATE_CHANGED")
    def instruction(step,cap,args,*,extra=None,modify=False):
        item=engine.instruction(step_id=step,facts={**facts,**(extra or {})})
        need(item.step_id==step and item.capability==cap and dict(item.arguments)==args
             and cap in document.capabilities,"VULSCAN_SPLIT_SELECTOR_CHANGED")
        if modify:
            need(item.step_type=="remediation" and item.approval_required
                 and item.approval_classification=="modifying"
                 and engine._steps[step].get("retry",{}).get("max_attempts")==1,
                 "VULSCAN_SPLIT_ACTION_BOUNDARY_CHANGED")
        else:
            need(item.step_type in {"diagnostic","verification"} and not item.approval_required,
                 "VULSCAN_SPLIT_READ_BOUNDARY_CHANGED")
        return item
    def read(step,cap,args,extra=None):
        instruction(step,cap,args,extra=extra)
        return reads.execute(cap,args)
    # Validate the complete declared graph before any provider write.
    for a,b in (
        ("read_source","source_gate"),("read_target_ci","ci_gate"),
        ("read_target_device","target_gate"),("claim_source","verify_claim"),
        ("verify_claim","claim_gate"),("find_existing_child","existing_child_gate"),
        ("create_child","verify_child"),("verify_child","child_gate"),
        ("create_lineage_note","verify_note"),("verify_note","note_gate"),
        ("complete_source","verify_source"),("verify_source","source_completion_gate"),
    ):edge(a,b)
    for step,name,value,next_step in (
        ("source_gate","exact_multi_node_same_company_ticket",True,"read_target_ci"),
        ("ci_gate","exact_target_active_same_company_ci",True,"read_target_device"),
        ("target_gate","all_target_CIs_and_device_UIDs_verified_by_existing_split_planner",True,"split_ledger_gate"),
        ("split_ledger_gate","existing_ticket_split_state_exact_and_idempotent",True,"claim_source"),
        ("claim_gate","exact_source_claim_provider_verified",True,"find_existing_child"),
        ("existing_child_gate","unique_exact_existing_child",True,"verify_child"),
        ("existing_child_gate","unique_exact_existing_child",False,"create_child"),
        ("child_gate","exact_created_child_CI_company_and_lineage_verified",True,"all_children_gate"),
        ("all_children_gate","all_unique_children_provider_verified_and_no_targets_missing",True,"create_lineage_note"),
        ("note_gate","exact_jason_internal_source_lineage_note_readback",True,"complete_source"),
        ("source_completion_gate","exact_source_complete_and_all_children_still_verified",True,"complete"),
    ):gate(step,name,value,next_step)
    need(engine.instruction(step_id="complete").step_type=="complete",
         "VULSCAN_SPLIT_TERMINAL_CHANGED")

    collection = _split_collection

    def ticket(step="read_source",child_id=None):
        wanted=ticket_id if child_id is None else child_id
        extra={} if child_id is None else {"created_child_ticket_id":child_id}
        return exact_ticket_search_record(
            read(step,"service.ticket.search",{"resource_id":wanted,"page_size":2},extra),
            ticket_id=wanted,client_id=client)

    source=ticket()
    had_plan=executor.store.has_plan(ticket_id)
    stable_keys=("id","companyID","ticketNumber","title","description","priority",
                 "issueType","subIssueType","ticketType","configurationItemID","assignedResourceID")
    need(all(key in source for key in stable_keys),"VULSCAN_SPLIT_SOURCE_SNAPSHOT_INCOMPLETE")
    stable={key:source[key] for key in stable_keys}
    def eligible(record,allow_complete=False):
        need(all(record.get(k)==v and k in record for k,v in stable.items()),
             "VULSCAN_SPLIT_SOURCE_VERSION_CHANGED")
        statuses={review.new_status_id,review.in_progress_status_id}
        if allow_complete:statuses.add(review.complete_status_id)
        need(record.get("queueID") in review.source_queue_ids and record.get("status") in statuses
             and record.get("assignedResourceID") in review.allowed_assignees,
             "VULSCAN_SPLIT_SOURCE_OWNERSHIP_CHANGED")
    eligible(source,allow_complete=had_plan)
    nodes=OperationalAutonomyMaintenance._vulscan_affected_nodes(source)
    need("vulnerability detected by vulscan" in str(source["title"]).casefold()
         and not TicketSplitExecutor.is_split_child_description(str(source["description"]))
         and 2<=len(nodes)<=40,"VULSCAN_SPLIT_SOURCE_TRIGGER_CHANGED")

    cis={}
    devices={}
    for node in nodes:
        args={"company_id":int(client),"name":node,"page_size":25}
        ci_result=read("read_target_ci","service.configuration.search",args,{"target_hostname":node})
        records=collection(ci_result,25)
        matches=[r for r in records if r.get("isActive") is True
                 and str(r.get("companyID"))==client
                 and str(r.get("rmmDeviceAuditHostname") or r.get("referenceTitle") or "").casefold()==node.casefold()
                 and str(r.get("referenceNumber") or "").strip()]
        need(len(matches)==1,"VULSCAN_SPLIT_CI_NOT_UNIQUE")
        uid=str(matches[0]["referenceNumber"]).strip()
        cis[node]=ci_result
        devices[uid]=read("read_target_device","endpoint.device.read",{"resource_id":uid},
                          {"target_device_uid":uid})
    request=replace(plan_json_vulscan_split(source_ticket=source,exact_client_id=client,
                  ci_search_by_hostname=cis,endpoint_read_by_uid=devices,
                  approved_site_uids=frozenset(review.site_uids)),
                  queue_id=review.jason_queue_id,status=review.new_status_id)
    material={"review":asdict(review),"source":stable}
    if selection_binding is not None:
        need(isinstance(selection_binding,str) and
             re.fullmatch(r"[a-f0-9]{64}",selection_binding) is not None,
             "VULSCAN_SPLIT_SELECTION_BINDING_INVALID")
        material["selection_binding"]=selection_binding
    binding=executor.digest(material)
    executor.bind(scope=scope,request=request,definition_binding=binding,
                  selection_binding=selection_binding)

    claim_args={"payload":{"id":ticket_id,"queueID":review.jason_queue_id,
                           "status":review.in_progress_status_id,
                           "billingCodeID":review.remote_support_billing_id}}
    complete_args={"payload":{"id":ticket_id,"status":review.complete_status_id}}
    complete_intent=executor.digest({"capability":"service.ticket.update","arguments":complete_args})
    def completion_claim_exists():
        return executor.store.operation(ticket_id,"source-completion",complete_intent) is not None
    def current(step="read_source"):
        record=ticket(step)
        eligible(record,allow_complete=completion_claim_exists())
        return record
    def claim_effect():
        record=current("verify_claim")
        status=record.get("status")
        if (record.get("queueID")==review.jason_queue_id
                and record.get("billingCodeID")==review.remote_support_billing_id
                and (status==review.in_progress_status_id
                     or status==review.complete_status_id and completion_claim_exists())):
            return ticket_id
        return None
    def require_claim(*,allow_complete=False):
        record=current()
        need(record.get("queueID")==review.jason_queue_id and
             record.get("billingCodeID")==review.remote_support_billing_id and
             (record.get("status")==review.in_progress_status_id or
              allow_complete and record.get("status")==review.complete_status_id
              and completion_claim_exists()),"VULSCAN_SPLIT_SOURCE_CLAIM_CHANGED")
        return record
    def update_receipt(output,fields):
        v=executor._action_data(output).get("jasonVerification")
        need(isinstance(v,Mapping) and v.get("readbackVerified") is True
             and str(v.get("ticketId"))==str(ticket_id)
             and isinstance(v.get("verifiedFields"),list)
             and fields.issubset(v["verifiedFields"]),"VULSCAN_SPLIT_UPDATE_RECEIPT_UNVERIFIED")
        return ticket_id
    instruction("claim_source","service.ticket.update",claim_args,
                extra={"trusted_exact_source_claim_arguments":claim_args},modify=True)
    executor.execute_verified_operation(scope=scope,source_ticket_id=ticket_id,
        key="source-claim",capability="service.ticket.update",arguments=claim_args,
        observe_effect=claim_effect,
        verify_receipt=lambda output:update_receipt(output,{"queueID","status","billingCodeID"}))

    def observe_child(target,payload,marker):
        require_claim(allow_complete=True)
        return observe_exact_split_child(request=request,target=target,read=read)
    def before_create(target,payload):
        require_claim()
        args={"payload":payload}
        instruction("create_child","service.ticket.create",args,
                    extra={"trusted_exact_next_child_create_arguments":args},modify=True)
    def after_create(target,payload,child_id):
        need(type(child_id) is int and child_id>0 and child_id!=ticket_id,
             "VULSCAN_SPLIT_CHILD_ID_INVALID")
        require_claim(allow_complete=True)

    result=executor.execute(scope=scope,request=request,definition_binding=binding,
                            selection_binding=selection_binding,
                            observe_child=observe_child,before_create=before_create,
                            after_create=after_create)
    def all_children():
        require_claim(allow_complete=True)
        need(len(result.children)==len(request.targets)
             and len({child.child_ticket_id for child in result.children})==len(request.targets),
             "VULSCAN_SPLIT_CHILD_SET_INCOMPLETE")
        for target,child in zip(request.targets,result.children):
            need(child.target_key==target.target_key.casefold()
                 and observe_child(target,executor.child_payload(request,target),
                                   executor.marker(request.source_ticket_number,target.target_key))==child.child_ticket_id,
                 "VULSCAN_SPLIT_CHILD_SET_CHANGED")
    all_children()
    child_summary=", ".join(f"{target.title.rsplit(' - ',1)[-1]} -> ticket {child.child_ticket_id}"
                            for target,child in zip(request.targets,result.children))
    note_payload={"ticketID":ticket_id,"title":"Jason - Multi-device VulScan Split",
                  "description":f"Jason split this multi-device VulScan alert into {len(result.children)} "
                  f"one-device child tickets. {child_summary}. "
                  "Each child has one verified Autotask CI and preserves this source ticket lineage.",
                  "noteType":3,"publish":2}
    note_args={"payload":note_payload}
    def note_effect():
        require_claim(allow_complete=True)
        records=_note_records(read("verify_note","service.ticket.notes.search",{"ticket_id":ticket_id}))
        matches=[r for r in records if str(r.get("title") or "").casefold()==note_payload["title"].casefold()]
        need(len(matches)<=1,"VULSCAN_SPLIT_LINEAGE_NOTE_AMBIGUOUS")
        if not matches:return None
        note=matches[0]
        need(all(k in note and note[k]==v for k,v in note_payload.items())
             and note.get("creatorResourceID")==review.jason_creator_id
             and type(note.get("id")) is int and note["id"]>0,
             "VULSCAN_SPLIT_LINEAGE_NOTE_CHANGED")
        return note["id"]
    def note_receipt(output):
        v=executor._action_data(output).get("jasonVerification")
        need(isinstance(v,Mapping) and v.get("readbackVerified") is True
             and v.get("creatorResourceId")==review.jason_creator_id
             and type(v.get("ticketNoteId")) is int and v["ticketNoteId"]>0,
             "VULSCAN_SPLIT_LINEAGE_RECEIPT_UNVERIFIED")
        return v["ticketNoteId"]
    instruction("create_lineage_note","service.ticket.note.create",note_args,
                extra={"trusted_exact_source_split_note_arguments":note_args},modify=True)
    if not completion_claim_exists():require_claim()
    note_id=executor.execute_verified_operation(scope=scope,source_ticket_id=ticket_id,
        key="source-lineage",capability="service.ticket.note.create",arguments=note_args,
        observe_effect=note_effect,verify_receipt=note_receipt)
    def complete_effect():
        all_children()
        need(note_effect()==note_id,"VULSCAN_SPLIT_LINEAGE_NOTE_CHANGED")
        record=current("verify_source")
        return ticket_id if record.get("status")==review.complete_status_id else None
    instruction("complete_source","service.ticket.update",complete_args,
                extra={"trusted_exact_source_completion_arguments":complete_args},modify=True)
    executor.execute_verified_operation(scope=scope,source_ticket_id=ticket_id,
        key="source-completion",capability="service.ticket.update",arguments=complete_args,
        observe_effect=complete_effect,verify_receipt=lambda output:update_receipt(output,{"status"}))
    need(complete_effect()==ticket_id,"VULSCAN_SPLIT_COMPLETION_UNVERIFIED")
    return {"status":"verified","terminal_step":"complete","source_ticket_id":ticket_id,
            "child_ticket_ids":tuple(c.child_ticket_id for c in result.children),
            "lineage_note_id":note_id,"created_count":result.created_count,
            "reused_count":result.reused_count}
