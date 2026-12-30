"""Offline licensing pilot. No registry binding, token access, writes or scheduling.

The caller supplies one authorized client's verified, dated snapshots. Graph
pages must come from a tenant-bound reader. Never accept caller-asserted
tenant metadata as authorization. Return account detail only within that client.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
import re

from connectors.microsoft_graph.group_reader import canonical_uuid


@dataclass(frozen=True)
class Mapping:
    sku: str
    term: str
    frequency: str
    service: int
    # Exact subscription and product pairs assigned to this one service.
    products: tuple[tuple[str, str], ...]
    basis: str


@dataclass(frozen=True)
class Scope:
    client: str
    tenant: str
    customer: str
    company: int
    contract: int
    lines: tuple[Mapping, ...]


@dataclass(frozen=True)
class Snapshot:
    owner: str | int
    day: date
    complete: bool
    data: dict


def require(ok):
    if not ok:
        raise ValueError("invalid or incomplete evidence")


def identifier(value):
    require(isinstance(value, str) and value and value == value.strip())
    return value


def count(value):
    require(type(value) is int and 0 <= value <= 10**9)
    return value


def day(value):
    from datetime import datetime
    return datetime.fromisoformat(value).date()


def graph_rows(pages):
    require(isinstance(pages, list) and 0 < len(pages) <= 100)
    seen = set()
    for i, page in enumerate(pages):
        require("error" not in page and isinstance(page["value"], list))
        # Continuations are evidence only. Never follow supplied URLs.
        if i + 1 < len(pages):
            identifier(page["@odata.nextLink"])
        else:
            require("@odata.nextLink" not in page)
        for row in page["value"]:
            key = identifier(row["id"]).lower()
            require(key not in seen)
            seen.add(key)
            yield row


def _groups(pages):
    groups = {}
    for item in graph_rows(pages):
        kind = identifier(item["@odata.type"])
        if kind != "#microsoft.graph.group":
            require(kind in ("#microsoft.graph.directoryRole", "#microsoft.graph.administrativeUnit"))
            continue
        key = canonical_uuid(item["id"])
        name = item.get("displayName")
        groups[key] = identifier(name) if name is not None else None
    return groups


def _directory_detail(row, memberships, skus):
    direct = _groups(memberships["memberOf"])
    all_groups = _groups(memberships["transitiveMemberOf"])
    # A group reachable both ways appears once, under direct membership.
    require(direct.keys() <= all_groups.keys())
    names = {k: direct.get(k) or name for k, name in all_groups.items()}

    def describe(ids):
        return [dict(id=k, name=names[k]) for k in sorted(ids)]

    sources, covered, seen = [], set(), set()
    states = row.get("licenseAssignmentStates")
    if states is not None:
        require(isinstance(states, list))
        for entry in states:
            sku = identifier(entry["skuId"]).lower()
            group = entry["assignedByGroup"]
            if group is not None:
                group = canonical_uuid(group)
            require((sku, group) not in seen)
            seen.add((sku, group))
            state = identifier(entry["state"])
            if state in ("Active", "ActiveWithError"):
                covered.add(sku)
            sources.append(dict(sku=sku, source="direct" if group is None else "group",
                                group_id=group, group_name=names.get(group),
                                state=state, error=entry.get("error")))
    return dict(direct_groups=describe(direct), nested_groups=describe(all_groups.keys() - direct.keys()),
                license_sources=sources if states is not None else None,
                unknown_source_skus=sorted(skus - covered))


def graph(data, *, include_unlicensed=False):
    capacity = {}
    for row in graph_rows(data["subscribedSkus"]):
        sku = identifier(row["skuId"]).lower()
        require(sku not in capacity)
        units = row["prepaidUnits"]
        capacity[sku] = (count(units["enabled"]), count(row["consumedUnits"]),
                         row["capabilityStatus"] != "Enabled" or
                         any(count(units[k]) for k in ("warning", "suspended", "lockedOut")))
    people, assigned = [], Counter()
    for row in graph_rows(data["users"]):
        require(isinstance(row["assignedLicenses"], list))
        skus = {identifier(item["skuId"]).lower() for item in row["assignedLicenses"]}
        details = {}
        if "memberships" in data:
            details = _directory_detail(row, data["memberships"][row["id"]], skus)
        if not skus and not include_unlicensed:
            continue
        require(type(row["accountEnabled"]) is bool)
        assigned.update(skus)
        people.append(dict(id=row["id"], name=identifier(row["displayName"]),
                           upn=identifier(row["userPrincipalName"]),
                           enabled=row["accountEnabled"], kind=row["userType"],
                           skus=sorted(skus), **details))
    return capacity, assigned, people


def purchases(data, customer):
    # Xvantage subscription list plus a projected detail for each active ID.
    # Never persist fulfillmentParameters or include raw responses in errors.
    pages = data["pages"]
    require(isinstance(pages, list) and 0 < len(pages) <= 100)
    total = count(pages[0]["pagination"]["total"])
    seen, active, seats = set(), set(), {}
    for page in pages:
        meta = page["pagination"]
        require(count(meta["offset"]) == len(seen) and count(meta["total"]) == total)
        require(isinstance(page["data"], list))
        for row in page["data"]:
            sub = identifier(row["id"])
            require(row["customerId"] == customer and sub not in seen)
            seen.add(sub)
            if row["status"] == "active":
                active.add(sub)
    require(len(seen) == total and active == set(data["details"]))
    for sub in active:
        detail = data["details"][sub]
        require(detail["id"] == sub and detail["customerId"] == customer
                and detail["status"] == "active")
        for item in detail["products"]:
            key = sub, identifier(item["mpn"])
            raw = str(item["quantity"])
            require(key not in seats and re.fullmatch(r"[0-9]{1,10}(?:[.]0+)?", raw))
            seats[key] = count(int(raw.split(".")[0]))
    return seats


def contract(data, scope, as_of):
    parent = data["parent"]
    require(parent["companyID"] == scope.company and parent["id"] == scope.contract)
    require(day(parent["startDate"]) <= as_of <= day(parent["endDate"]))
    services, current, future = {}, defaultdict(list), defaultdict(list)
    for row in data["services"]:
        require(row["contractID"] == scope.contract and row["id"] not in services)
        services[count(row["id"])] = count(row["serviceID"])
    for row in data["units"]:
        require(row["contractID"] == scope.contract)
        service = services[row["contractServiceID"]]
        require(service == row["serviceID"])
        start, end = day(row["startDate"]), day(row["endDate"])
        require(start <= end)
        if start <= as_of <= end:
            current[service].append(count(row["units"]))
        elif start > as_of:
            future[service].append((start.isoformat(), count(row["units"])))
    return Counter(services.values()), current, future


def reconcile(scope, as_of, *, microsoft=None, ingram=None, autotask=None):
    """Dates are contract-local. None means unavailable, never zero."""
    for value in (scope.client, scope.tenant, scope.customer):
        identifier(value)
    require(count(scope.company) and count(scope.contract) and scope.lines)
    mapped, services, skus = set(), set(), set()
    for line in scope.lines:
        require(count(line.service) and line.service not in services and line.products)
        services.add(line.service)
        skus.add(identifier(line.sku).lower())
        identifier(line.term)
        identifier(line.frequency)
        for sub, mpn in line.products:
            pair = identifier(sub), identifier(mpn)
            require(pair not in mapped)
            mapped.add(pair)

    issues = []

    def read(name, evidence, owner, parse):
        if evidence is None or evidence.complete is not True or evidence.day != as_of:
            issues.append((name, "missing, stale or incomplete"))
            return None
        try:
            require(evidence.owner == owner)
            return parse(evidence.data)
        except (KeyError, ValueError, AttributeError, TypeError, IndexError):
            issues.append((name, "invalid, ambiguous or wrong owner"))
            return None

    ms = read("Microsoft", microsoft, scope.tenant,
              lambda d: graph(d, include_unlicensed="memberships" in d))
    directory = ms[2] if ms and "memberships" in microsoft.data else None
    if directory is not None:
        ms = ms[0], ms[1], [person for person in directory if person["skus"]]
    im = read("Ingram", ingram, scope.customer, lambda d: purchases(d, scope.customer))
    at = read("Autotask", autotask, scope.company, lambda d: contract(d, scope, as_of))
    if im is not None and set(im) - mapped:
        issues.append(("Ingram", "unmapped products", len(set(im) - mapped)))
    if at and set(at[0]) - services:
        issues.append(("Autotask", "unmapped services", len(set(at[0]) - services)))
    lines, inventory = [], {}
    for line in scope.lines:
        bought = billed = delta = None
        upcoming = []
        if im is not None:
            if all(pair in im for pair in line.products):
                bought = sum(im[pair] for pair in line.products)
            else:
                issues.append((line.service, "missing active subscription or product"))
        if at:
            matches, current, future = at
            if matches[line.service] == 1 and len(current[line.service]) == 1:
                billed = current[line.service][0]
                upcoming = sorted(future[line.service])
            else:
                issues.append((line.service, "missing or ambiguous effective units"))
        if line.basis != "purchased":
            issues.append((line.service, "review agreement basis"))
        elif bought is not None and billed is not None:
            delta = billed - bought
            if delta:
                issues.append((line.service, "short" if delta < 0 else "excess", delta))
        lines.append(dict(service=line.service, sku=line.sku.lower(), term=line.term,
                          frequency=line.frequency, purchased=bought, units=billed,
                          variance=delta, upcoming=upcoming))
    if ms:
        capacity, assigned, people = ms
        for sku in sorted(skus | set(capacity) | set(assigned)):
            n = assigned[sku]
            enabled, consumed, mixed = capacity.get(sku, (None, None, True))
            if sku not in skus:
                issues.append((sku, "unmapped Microsoft SKU"))
            if mixed or consumed != n or (enabled is not None and enabled < n):
                issues.append((sku, "review capacity or assignments"))
            else:
                group = [r["purchased"] for r in lines if r["sku"] == sku]
                if group and None not in group and sum(group) != enabled:
                    issues.append((sku, "check other suppliers or mappings"))
            inventory[sku] = dict(enabled=enabled, assigned=n, consumed=consumed,
                                  spare=None if mixed or consumed != n else enabled - n)
    return dict(client=scope.client, as_of=as_of.isoformat(), issues=issues,
                **({"directory": directory} if directory is not None else {}),
                lines=lines, inventory=inventory if ms else None,
                licensed_accounts=len(ms[2]) if ms else None, accounts=ms[2] if ms else None)


def _pages(fetch, resource, select):
    pages, seen = [], set()
    params = {"$select": select}
    for _ in range(100):
        page = fetch("microsoft", resource, **params)
        pages.append(page)
        if "@odata.nextLink" not in page:
            break
        link = identifier(page["@odata.nextLink"])
        require(link.startswith("https://graph.microsoft.com/v1.0/" + resource + "?")
                and len(link) <= 4096 and link not in seen)
        seen.add(link)
        params = {"continuation": link}
    else:
        raise ValueError("page limit")
    return pages


def directory_pages(fetch, *, include_groups=False):
    data = {}
    fields = {
        "users": "id,displayName,userPrincipalName,accountEnabled,userType,assignedLicenses",
        "subscribedSkus": "id,skuId,consumedUnits,prepaidUnits,capabilityStatus",
    }
    if include_groups:
        fields["users"] += ",licenseAssignmentStates"
        fields["subscribedSkus"] += ",skuPartNumber"
    for resource, select in fields.items():
        data[resource] = _pages(fetch, resource, select)
    if include_groups:
        data["memberships"] = {}
        for row in graph_rows(data["users"]):
            uid = canonical_uuid(row["id"])
            data["memberships"][row["id"]] = {
                relation: _pages(fetch, f"users/{uid}/{relation}", "id,displayName")
                for relation in ("memberOf", "transitiveMemberOf")
            }
    return data


def collect(scope, as_of, read):
    """Build one report through an injected, preauthorized read-only adapter.

    read(scope, source, resource, parameters) returns a Snapshot with actual
    verified owner, observation date and page completeness. The adapter owns
    authorization, retry, time zone normalization, provider URL checks and
    audit. It must finish Autotask pagination and strip sensitive fields.
    No network or identity is configured by this pilot.
    """
    reconcile(scope, as_of)  # validate configuration before requesting data
    errors = []

    def fetch(source, resource, **params):
        page = read(scope, source, resource, params)
        require(isinstance(page, Snapshot) and page.complete is True and page.day == as_of)
        owner = {"microsoft": scope.tenant, "ingram": scope.customer, "autotask": scope.company}
        require(page.owner == owner[source])
        return page.data

    def subscriptions():
        pages, details, seen = [], {}, set()
        total = None
        for _ in range(100):
            page = fetch("ingram", "subscriptions", customerId=scope.customer,
                         offset=len(seen), limit=50)
            meta = page["pagination"]
            if total is None:
                total = count(meta["total"])
            require(total == meta["total"] and count(meta["offset"]) == len(seen))
            require(len(page["data"]) <= 50 and (page["data"] or total == 0))
            pages.append(page)
            for row in page["data"]:
                key = identifier(row["id"])
                require(row["customerId"] == scope.customer and key not in seen
                        and re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", key))
                seen.add(key)
            require(len(seen) <= total)
            if len(seen) == total:
                break
        else:
            raise ValueError("page limit")
        for page in pages:
            for row in page["data"]:
                if row["status"] == "active":
                    sub = row["id"]
                    details[sub] = fetch("ingram", "subscription", subscriptionId=sub)
        return dict(pages=pages, details=details)

    def agreement():
        parent = fetch("autotask", "Contracts", id=scope.contract)
        require(parent["id"] == scope.contract and parent["companyID"] == scope.company)
        return dict(parent=parent,
                    services=fetch("autotask", "ContractServices", contractID=scope.contract),
                    units=fetch("autotask", "ContractServiceUnits", contractID=scope.contract))

    evidence = {}
    for source, owner, load in (("microsoft", scope.tenant, lambda: directory_pages(fetch)),
                                ("ingram", scope.customer, subscriptions),
                                ("autotask", scope.company, agreement)):
        try:
            evidence[source] = Snapshot(owner, as_of, True, load())
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
            errors.append((source, type(exc).__name__))
    report = reconcile(scope, as_of, **evidence)
    report["read_errors"] = errors
    return report


@dataclass(frozen=True)
class ManagedUserScope:
    """Exact, independently verified client and contract mapping.

    The read adapter must establish these bindings before supplying evidence.
    A scope is not an authorization or permission grant.
    """
    client: str
    tenant: str
    company: int
    contract: int
    tracking_product: int
    managed_bundle: int


def _positive_id(value):
    require(count(value) > 0)
    return value


def _supported_contacts(data, scope, as_of):
    """Count explicit effective tracking associations, not Microsoft seats.

    Contacts and associations are normalized by the governed read adapter;
    no assumption about the native ContactBillingProductAssociations schema.
    Complete evidence includes the eligible contacts and their association
    effective periods, with company and product ownership independently proven.
    """
    contacts, associations, active = {}, set(), set()
    for row in data["contacts"]:
        key = _positive_id(row["contact_id"])
        require(_positive_id(row["company_id"]) == scope.company and key not in contacts
                and type(row["active"]) is bool)
        contacts[key] = row["active"]
    for row in data["associations"]:
        key = _positive_id(row["association_id"])
        contact = _positive_id(row["contact_id"])
        require(key not in associations and _positive_id(row["company_id"]) == scope.company
                and _positive_id(row["product_id"]) == scope.tracking_product and contact in contacts)
        associations.add(key)
        start = day(row["start"])
        end = day(row["end"]) if row["end"] is not None else date.max
        require(start <= end)
        if start <= as_of <= end:
            # Conflicting or duplicate current membership must not silently
            # become a billing change.
            require(contact not in active and contacts[contact] is True)
            active.add(contact)
    return active


def _contact_review(people, contacts, supported):
    """Flag exact UPN/email comparisons for review. Never infer support from a license."""
    users, records = defaultdict(list), defaultdict(list)
    for person in people:
        users[person["upn"].casefold()].append(person)
    missing_email = []
    for row in contacts:
        email = row.get("email")
        if not isinstance(email, str) or not email.strip() or email.count("@") != 1:
            missing_email.append(row["contact_id"])
            continue
        records[email.strip().casefold()].append(row)
    review = []
    for key in sorted(users.keys() | records.keys()):
        accounts, matches = users[key], records[key]
        flags = []
        if len(accounts) > 1 or len(matches) > 1:
            flags.append("ambiguous_address")
        elif not accounts:
            flags.append("no_matching_upn")
        else:
            person = accounts[0]
            if not matches:
                flags.append("no_matching_contact")
            elif not matches[0]["active"]:
                flags.append("inactive_contact")
            if not person["enabled"]:
                flags.append("disabled")
            if not person["skus"]:
                flags.append("unlicensed")
            if person["kind"] != "Member":
                flags.append("non_member")
            if (person["enabled"] and person["skus"] and person["kind"] == "Member"
                    and (not matches or matches[0]["contact_id"] not in supported)):
                flags.append("licensed_member_without_support_link")
        if flags:
            ids = sorted(row["contact_id"] for row in matches)
            review.append(dict(user_ids=sorted(p["id"] for p in accounts), contact_ids=ids,
                               supported_ids=sorted(supported.intersection(ids)), flags=flags))
    for cid in sorted(missing_email):
        review.append(dict(user_ids=[], contact_ids=[cid], supported_ids=[cid] if cid in supported else [],
                           flags=["contact_email_unavailable"]))
    return review


def _managed_bundle_units(data, scope, as_of):
    parent = data["parent"]
    require(_positive_id(parent["companyID"]) == scope.company
            and _positive_id(parent["id"]) == scope.contract)
    require(day(parent["startDate"]) <= as_of <= day(parent["endDate"]))
    bundles = {}
    for row in data["bundles"]:
        key = _positive_id(row["id"])
        require(_positive_id(row["contractID"]) == scope.contract and key not in bundles)
        bundles[key] = _positive_id(row["serviceBundleID"])
    matching = [key for key, bundle in bundles.items() if bundle == scope.managed_bundle]
    require(len(matching) == 1)
    current, future = [], []
    for row in data["bundle_units"]:
        key = _positive_id(row["contractServiceBundleID"])
        require(_positive_id(row["contractID"]) == scope.contract and key in bundles
                and _positive_id(row["serviceBundleID"]) == bundles[key])
        start, end = day(row["startDate"]), day(row["endDate"])
        require(start <= end)
        quantity = count(row["units"])
        if key != matching[0]:
            continue
        if start <= as_of <= end:
            current.append(quantity)
        elif start > as_of:
            future.append((start.isoformat(), quantity))
    require(len(current) == 1)
    return current[0], sorted(future)


def reconcile_managed_users(scope, as_of, *, microsoft=None, autotask=None, compare_contacts=False):
    """Read-only managed-user variance; never grant write authority.

    Licensed directory accounts and contact-based managed-user quantities
    are deliberately separate. The authorized caller supplies independently
    bound, complete, same-day snapshots. Missing, stale, cross-client or
    ambiguous evidence is unavailable, never zero. No provider is contacted.
    """
    require(isinstance(scope, ManagedUserScope) and type(as_of) is date)
    identifier(scope.client)
    require(canonical_uuid(scope.tenant) == scope.tenant)
    for value in (scope.company, scope.contract, scope.tracking_product, scope.managed_bundle):
        _positive_id(value)
    issues = []

    def read(source, snapshot, owner, parse):
        if (not isinstance(snapshot, Snapshot) or snapshot.complete is not True
                or snapshot.day != as_of or snapshot.owner != owner):
            issues.append((source, "missing, stale, incomplete or wrong owner"))
            return None
        try:
            return parse(snapshot.data)
        except (KeyError, TypeError, ValueError, AttributeError, IndexError, OverflowError):
            issues.append((source, "invalid or ambiguous evidence"))
            return None

    def license_counts(data):
        _, _, people = graph(data, include_unlicensed=compare_contacts)
        if compare_contacts:
            # The optional ID-only report cannot trust arbitrary adapter strings.
            for person in people:
                require(canonical_uuid(person["id"]) == person["id"])
        licensed = [p for p in people if p["skus"]]
        return len(licensed), sum(p["enabled"] and p["kind"] == "Member" for p in licensed), people

    require(type(compare_contacts) is bool)
    ms = read("Microsoft", microsoft, scope.tenant, license_counts)
    links = read("Autotask contacts", autotask, scope.company,
                 lambda data: _supported_contacts(data, scope, as_of))
    supported = len(links) if links is not None else None
    units = read("Autotask bundle", autotask, scope.company,
                 lambda data: _managed_bundle_units(data, scope, as_of))
    desired = supported if ms is not None and supported is not None and units is not None else None
    billed = units[0] if units is not None else None
    if ms is not None and supported is not None and ms[1] != supported:
        issues.append(("directory comparison", "licensed members differ from supported contacts"))
    future = units[1] if units is not None else None
    if future:
        issues.append(("Autotask bundle", "review separately scheduled unit changes"))
    detail = {}
    if compare_contacts:
        detail["contact_review"] = (None if desired is None else
                                    _contact_review(ms[2], autotask.data["contacts"], links))
    return dict(client=scope.client, as_of=as_of.isoformat(), **detail,
                licensed_accounts=ms[0] if ms is not None else None,
                enabled_licensed_members=ms[1] if ms is not None else None,
                supported_contacts=supported, current_units=billed,
                desired_units=desired,
                variance=billed - desired if desired is not None else None,
                future_units=future, issues=issues, write_authority=False)


def collect_managed_users(scope, as_of, read, *, compare_contacts=False):
    """Collect one read-only managed-user report through the existing adapter.

    The adapter must be authorized independently of this function, finish
    provider pagination, bind tenant/company ownership, confirm native
    association metadata and normalize contacts/associations to the
    _supported_contacts contract. Logical selectors below are not raw API
    filters; a missing, unsupported or ambiguous native selector must deny.
    """
    reconcile_managed_users(scope, as_of, compare_contacts=compare_contacts)  # validate before reads
    errors = []

    def fetch(source, resource, **params):
        evidence = read(scope, source, resource, params)
        owner = {"microsoft": scope.tenant, "autotask": scope.company}[source]
        require(isinstance(evidence, Snapshot) and evidence.complete is True
                and evidence.day == as_of and evidence.owner == owner)
        return evidence.data

    def agreement():
        parent = fetch("autotask", "Contracts", id=scope.contract)
        require(_positive_id(parent["id"]) == scope.contract
                and _positive_id(parent["companyID"]) == scope.company
                and day(parent["startDate"]) <= as_of <= day(parent["endDate"]))
        contacts = fetch("autotask", "Contacts", company_id=scope.company)
        ids = set()
        for row in contacts:
            key = _positive_id(row["contact_id"])
            require(_positive_id(row["company_id"]) == scope.company
                    and key not in ids and type(row["active"]) is bool)
            ids.add(key)
        associations = (fetch("autotask", "ContactBillingProductAssociations",
                              company_id=scope.company,
                              contact_ids=tuple(sorted(ids)),
                              product_id=scope.tracking_product) if ids else [])
        return dict(parent=parent, contacts=contacts, associations=associations,
                    bundles=fetch("autotask", "ContractServiceBundles", contractID=scope.contract),
                    bundle_units=fetch("autotask", "ContractServiceBundleUnits", contractID=scope.contract))

    evidence = {}
    for source, owner, load in (("microsoft", scope.tenant, lambda: directory_pages(fetch)),
                                ("autotask", scope.company, agreement)):
        try:
            evidence[source] = Snapshot(owner, as_of, True, load())
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, OverflowError) as exc:
            errors.append((source, type(exc).__name__))
    report = reconcile_managed_users(scope, as_of, compare_contacts=compare_contacts, **evidence)
    report["read_errors"] = errors
    return report
