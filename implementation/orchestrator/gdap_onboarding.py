"""Read-only GDAP onboarding. No invitations, grants, binding writes or scheduling.

The host supplies an approved tenant/domain and dedicated group ID via Binding.
Rerun after external approval. Only a complete, freshly authorized inventory
qualifies as verified. Drafts are planning data, never executable requests.
"""
from dataclasses import replace
from datetime import datetime
import re

from connectors.microsoft_graph.group_reader import canonical_uuid
from .license_reconciliation import graph, graph_rows, identifier, require
from .partner_authorization import GRAPH, _roles
from .partner_licensing import ConsentRequired

DIRECTORY_READERS = "88d8e3e3-8f55-4a1e-953a-9b9898b8876b"
RELATIONS = GRAPH + "tenantRelationships/delegatedAdminRelationships"


def _draft(client, names, prefix):
    base = f"{identifier(prefix)} - {client}"
    for n in range(len(names) + 1):
        suffix = f" - {n+1}" if n else ""
        name = base[:50-len(suffix)].rstrip() + suffix
        if name.casefold() not in names:
            return dict(displayName=name, duration="P730D", autoExtendDuration="P180D",
                        accessDetails={"unifiedRoles": [{"roleDefinitionId": DIRECTORY_READERS}]})


def onboard(auth, client, *, prefix="AOT - Directory Read", include_users=False):
    """Only accept the host's authorized client key. No tenant lookup by display name."""
    b = auth.bindings.get(identifier(client))
    if not auth.ready or b is None:
        raise PermissionError("Verified partner session and client binding required")
    require(b.reader_role_id == DIRECTORY_READERS)
    group = canonical_uuid(b.group_id)
    tenant = canonical_uuid(b.scope.tenant)
    now = auth.clock()
    names, seen = set(), set()
    missing, expired, pending, candidates = [], [], [], []
    unbound = set()
    for row in auth._rows(RELATIONS):
        rid = identifier(row["id"])
        require(rid not in seen and re.fullmatch(r"[A-Za-z0-9_-]+", rid))
        seen.add(rid)
        name = identifier(row["displayName"]).casefold()
        names.add(name)
        owner = (row.get("customer") or {}).get("tenantId")
        if not owner and row["status"] in {"created", "approvalPending"}:
            require(rid != b.relationship_id)
            unbound.add(name)
            continue
        owner = canonical_uuid(owner)
        if owner != tenant:
            require(rid != b.relationship_id)
            continue
        require(not any(other.scope.client != client and other.relationship_id == rid
                        for other in auth.bindings.values()))
        status = row["status"]
        if status in {"expired", "terminated"}:
            expired.append(rid)
            continue
        if status in {"created", "approvalPending", "approved", "activating"}:
            if DIRECTORY_READERS in _roles(row):
                pending.append((rid, status))
            continue
        if status != "active":
            return dict(client=client, status="review_relationship", relationship=rid)
        end = datetime.fromisoformat(row["endDateTime"].replace("Z", "+00:00"))
        require(end.tzinfo is not None)
        if end <= now:
            expired.append(rid)
        elif DIRECTORY_READERS not in _roles(row):
            missing.append(rid)
        else:
            candidates.append((rid, end))

    result = dict(client=client, tenant=tenant, expired=sorted(expired),
                  missing_reader=sorted(missing))
    # Do not silently replace an explicitly pinned relationship.
    if b.relationship_id and b.relationship_id not in seen:
        return dict(result, status="review_missing_binding")
    if not candidates:
        if pending:
            return dict(result, status="await_relationship", pending=sorted(pending))
        # Anonymous invitations cannot confer access. Check for a name collision
        # before suggesting another invitation for the same client.
        draft = _draft(client, names - unbound, prefix)
        if draft["displayName"].casefold() in unbound:
            return dict(result, status="review_unbound_request")
        draft["customer"] = {"tenantId": tenant}
        reason = "no_relationship"
        if expired:
            reason = "expired_or_terminated"
        if missing:
            reason = "missing_role"
        return dict(result, status="request_relationship", reason=reason,
                    draft=draft, customer_approval_required=True)

    options = []
    for rid, end in candidates:
        state, extra = "assign_reader", False
        rows = auth._rows(f"{RELATIONS}/{rid}/accessAssignments")
        matches = [a for a in rows if a["accessContainer"]["accessContainerType"] == "securityGroup"
                   and a["accessContainer"]["accessContainerId"] == group
                   and a["status"] != "deleted"]
        if len(matches) > 1:
            state = "review_assignment"
        elif matches:
            assignment = matches[0]
            if assignment["status"] == "pending":
                state = "await_assignment"
            elif assignment["status"] != "active":
                state = "review_assignment"
            else:
                roles = _roles(assignment)
                extra = bool(roles - {DIRECTORY_READERS})
                state = "check_membership" if DIRECTORY_READERS in roles else "add_reader"
        options.append((rid, end, state, extra))

    # Prefer an existing working assignment over proposing another. Never guess
    # when more than one equivalent target remains.
    usable = [o for o in options if o[2] == "check_membership"]
    choices = usable or options
    if b.relationship_id:
        choices = [o for o in choices if o[0] == b.relationship_id]
    if len(choices) != 1:
        return dict(result, status="review_binding", candidates=sorted(o[0] for o in options))
    rid, end, state, extra = choices[0]
    result.update(relationship=rid, expires=end.isoformat(), group=group,
                  reader_role=DIRECTORY_READERS, additional_group_roles=extra)
    if state != "check_membership":
        return dict(result, status=state)
    if not auth._member(group):
        return dict(result, status="missing_group_membership")
    try:
        snapshot = auth._reader(replace(b, relationship_id=rid)).read(client, include_groups=True)
    except ConsentRequired:
        return dict(result, status="consent_required")
    except PermissionError:
        return dict(result, status="access_unverified")
    require(snapshot.complete is True and snapshot.owner == tenant)
    data = snapshot.data
    capacity, assigned, people = graph(data, include_unlicensed=True)
    licensed = [p for p in people if p["skus"]]
    if include_users is True:
        # Keep the existing licensed-only field and disclose each person once.
        result["licensed_users"] = licensed
        result["unlicensed_users"] = [p for p in people if not p["skus"]]
        enabled = sum(p["enabled"] for p in people)
        members = sum(p["kind"] == "Member" for p in people)
        guests = sum(p["kind"] == "Guest" for p in people)
        result["counts"] = dict(total=len(people), enabled=enabled, disabled=len(people) - enabled,
                                members=members, guests=guests, other=len(people) - members - guests,
                                licensed=len(licensed), unlicensed=len(people) - len(licensed))
        result["skus"] = {}
        for row in graph_rows(data["subscribedSkus"]):
            sku = row["skuId"].lower()
            result["skus"][sku] = dict(part_number=identifier(row["skuPartNumber"]),
                                        assigned=assigned[sku], consumed=capacity[sku][1])
        result["pages"] = {key: len(data[key]) for key in ("users", "subscribedSkus")}
        for relation in ("memberOf", "transitiveMemberOf"):
            result["pages"][relation] = sum(len(m[relation]) for m in data["memberships"].values())
    return dict(result, status="verified", licensed_accounts=len(licensed))
