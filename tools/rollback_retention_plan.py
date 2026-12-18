"""Pure, reusable historical rollback archive admission.

This module selects a bounded review scope; it never deletes, exports, starts,
or modifies a container. Exact native execution and Owner authorization remain
outside this planner.
"""
from datetime import datetime, timezone, timedelta
import hashlib
import json
import re

NAME = re.compile(r"(jason-(?:runtime|mcp-pilot|mcp|teams-gateway))-rollback-(\d{8}T\d{6}Z)\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")
HEX = re.compile(r"[0-9a-f]{64}\Z")
HARD_MAX_ARCHIVE_BYTES = 536870912
POLICY_FIELDS = frozenset({
    "schema_version", "minimum_stopped_age_days",
    "minimum_retained_per_equivalent_group",
    "maximum_retirements_per_approved_transaction",
    "maximum_archive_bytes_per_container",
    "minimum_archive_free_bytes_after_reservation",
    "exact_authenticated_owner_approval_required",
    "archive_and_readback_before_removal_required",
    "preserve_native_capacity_limit", "configuration_equivalence",
})
V2_POLICY_FIELDS = POLICY_FIELDS | frozenset({
    "minimum_verified_retained_per_service",
    "cold_restore_required",
    "automatic_assessment_required",
})
V2_EXTENDED_POLICY_FIELDS = V2_POLICY_FIELDS | {"maximum_image_layers"}

ROLE_NAME = re.compile(r"(jason-[a-z0-9][a-z0-9-]{0,63})-rollback-([A-Za-z0-9][A-Za-z0-9_.-]{0,127})\Z")
HISTORICAL_FIELDS = frozenset({
    "scope.rollback_container_capacity_before.existing_names.[]",
    "scope.bounded_objective_continuation.rollback_container_capacity_revalidated.stopped_names.[]",
    "scope.bounded_objective_continuation.rollback_container_capacity_revalidated.after_stopped_names.[]",
})


def need(ok, code):
    if not ok:
        raise PermissionError("ROLLBACK_RETENTION_" + code)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def validate_policy(policy):
    need(isinstance(policy, dict) and (
        (set(policy) == POLICY_FIELDS and policy.get("schema_version") == "1.0") or
        (set(policy) in (V2_POLICY_FIELDS, V2_EXTENDED_POLICY_FIELDS) and policy.get("schema_version") == "2.0")
    ), "POLICY_SCHEMA")
    if policy["schema_version"] == "2.0":
        need(type(policy["minimum_verified_retained_per_service"]) is int
             and 2 <= policy["minimum_verified_retained_per_service"] <= 16
             and policy["cold_restore_required"] is True
             and policy["automatic_assessment_required"] is True,
             "VERIFIED_SERVICE_RETENTION_POLICY")
        if "maximum_image_layers" in policy:
            need(type(policy["maximum_image_layers"]) is int and
                 128 <= policy["maximum_image_layers"] <= 1024, "IMAGE_LAYER_POLICY_BOUNDS")

    ranges = {"minimum_stopped_age_days": (7, 365),
              "minimum_retained_per_equivalent_group": (1, 16),
              "maximum_retirements_per_approved_transaction": (1, 6),
              "maximum_archive_bytes_per_container": (1048576, HARD_MAX_ARCHIVE_BYTES),
              "minimum_archive_free_bytes_after_reservation": (1073741824, 107374182400)}
    need(all(type(policy[k]) is int and lo <= policy[k] <= hi
             for k, (lo, hi) in ranges.items()), "POLICY_BOUNDS")
    need(all(policy[k] is True for k in ("exact_authenticated_owner_approval_required",
             "archive_and_readback_before_removal_required", "preserve_native_capacity_limit")),
         "POLICY_SAFETY")
    need(policy["configuration_equivalence"] in
         ("exact_effective_configuration", "archive_historical_environment"),
         "POLICY_EQUIVALENCE")
    return dict(policy)


def normalize_inspect(row):
    host = dict(row["HostConfig"])
    if isinstance(host.get("Mounts"), list):
        host["Mounts"] = sorted(host["Mounts"], key=canonical)
    return {**row, "HostConfig": host, "Mounts": sorted(row["Mounts"], key=canonical)}


def descriptor(row, *, now, policy, retained_point=False):
    policy = validate_policy(policy)
    max_archive = policy["maximum_archive_bytes_per_container"]
    name = row.get("Name", "")[1:]
    m = NAME.fullmatch(name)
    # V2 retains the existing exact age, source, archive-size and stopped-state
    # gates for newer scoped names. Native execution separately verifies all
    # Root references, surviving service receipts, archive/cold restoration,
    # immutable Owner scope and current Docker identity before removal.
    if m is None and policy["schema_version"] == "2.0":
        m = ROLE_NAME.fullmatch(name)
    if m is None:
        return None
    state = row.get("State", {})
    try:
        stopped_at = datetime.fromisoformat(state["FinishedAt"].replace("Z","+00:00"))
        if NAME.fullmatch(name):
            when = datetime.strptime(m[2], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        else:
            when = datetime.fromisoformat(row["Created"].replace("Z","+00:00"))
    except (KeyError, ValueError, TypeError, AttributeError):
        return None
    if (stopped_at.utcoffset() is None or stopped_at.year < 2000
            or when.utcoffset() is None or when.year < 2000 or when > now or stopped_at > now):
        return None
    revision = row.get("Config", {}).get("Labels", {}).get("com.teamaot.jason.source_revision", "")
    mounts = row.get("Mounts")
    image = row.get("Image", "")
    rootfs = row.get("SizeRootFs")
    rw = row.get("SizeRw")
    if not ((retained_point and policy["schema_version"] == "2.0" or
             now - max(when, stopped_at) >= timedelta(days=policy["minimum_stopped_age_days"]))
            and state.get("Status") == "exited" and state.get("Running") is False
            and state.get("Pid") == 0
            and HEX.fullmatch(row.get("Id", "")) and SHA.fullmatch(revision)
            and image.startswith("sha256:") and HEX.fullmatch(image[7:])
            and row.get("HostConfig", {}).get("AutoRemove") is False
            and isinstance(mounts, list) and all(x.get("Type") == "bind" for x in mounts)
            and type(rootfs) is int and 0 < rootfs
            and type(rw) is int and 0 <= rw
            and ((retained_point and policy["schema_version"] == "2.0")
                 or (rootfs < max_archive and rw < max_archive))):
        return None
    normalized = normalize_inspect(row)
    config = {k:v for k,v in row["Config"].items() if k != "Hostname"}
    configuration = {"config": config, "host": normalized["HostConfig"],
                     "mounts": normalized["Mounts"]}
    config_digest = digest(configuration)
    # The immutable image ID and source revision must match independently.
    # Only historical image-tag spelling and environment values may differ;
    # both exact configurations are separately bound and archived. This is
    # NOT a claim that the remaining sibling can recreate the retired ID.
    equivalence = configuration
    if policy["configuration_equivalence"] == "archive_historical_environment":
        equivalence = {**configuration, "config": {
            k:v for k,v in config.items() if k not in ("Env","Image")}}
    equivalence_digest = digest(equivalence)
    return {"name": name, "role": m[1], "id": row["Id"], "image": image,
             "revision": revision, "created_name_at": when.isoformat(),
            "stopped_at": stopped_at.isoformat(),
            "metadata_sha256": digest(normalized), "configuration_sha256": config_digest, "equivalence_sha256": equivalence_digest, "rootfs_bytes": rootfs,
            "writable_bytes": rw}


def assess(rows, *, inventory, maximum, free_slots, now, policy, excluded_ids=(), verified_points=None):
    policy = validate_policy(policy)
    need(type(maximum) is int and 0 < maximum <= 100
         and type(free_slots) is int and 1 <= free_slots <= 6, "CAPACITY_POLICY")
    need(isinstance(inventory, list) and inventory == sorted(set(inventory))
         and len(inventory) <= maximum, "INVENTORY")
    needed = max(0, len(inventory) + free_slots - maximum)
    need(len(rows) == len(inventory)
         and sorted(r["Name"][1:] for r in rows) == inventory
         and len({r["Id"] for r in rows}) == len(rows), "INVENTORY_CHANGED")
    if policy["schema_version"] == "2.0":
        return assess_verified_services(rows, inventory=inventory, maximum=maximum,
            needed=needed, now=now, policy=policy, excluded_ids=excluded_ids,
            verified_points=verified_points)
    groups = {}
    for row in rows:
        d = descriptor(row, now=now, policy=policy)
        if d:
            groups.setdefault((d["role"], d["image"], d["revision"], d["equivalence_sha256"]), []).append(d)
    eligible = []
    for group in groups.values():
        group.sort(key=lambda d: d["created_name_at"])
        retain = policy["minimum_retained_per_equivalent_group"]
        retained = group[-retain:]
        eligible.extend({"target": d, "retained_siblings": retained}
                        for d in group[:-retain] if d["id"] not in excluded_ids)
    eligible.sort(key=lambda d: (d["target"]["created_name_at"], d["target"]["name"]))
    return {"required_retirements": needed, "eligible_retirements": eligible,
            "historical_equivalence_groups": len(groups),
            "historical_candidates": sum(len(group) for group in groups.values()),
            "available_slots": maximum-len(inventory)}


def assess_verified_services(rows, *, inventory, maximum, needed, now, policy,
                             excluded_ids, verified_points):
    # This is selection only. Native custody and receipt validation provide
    # verified_points, never a caller-supplied execution permission.
    need(isinstance(verified_points, dict), "VERIFIED_ROLLBACK_EVIDENCE_REQUIRED")
    points = {}
    candidates = []
    for row in rows:
        retained = descriptor(row, now=now, policy=policy, retained_point=True)
        if retained is not None:
            points.setdefault(retained["role"], []).append(retained)
        target = descriptor(row, now=now, policy=policy)
        if target is not None:
            candidates.append(target)
    keep = policy["minimum_verified_retained_per_service"]
    evidence = {}
    protected = set(excluded_ids)
    for role, group in points.items():
        group.sort(key=lambda d: (d["stopped_at"], d["created_name_at"], d["id"]), reverse=True)
        # Also protect the newest observed points, even if not yet verified.
        protected.update(d["id"] for d in group[:keep])
        verified = []
        for d in group:
            proof = verified_points.get(d["id"])
            if (isinstance(proof, dict)
                    and set(proof) == {"role", "image", "revision", "receipt_sha256"}
                    and proof["role"] == role and proof["image"] == d["image"]
                    and proof["revision"] == d["revision"]
                    and isinstance(proof["receipt_sha256"], str)
                    and HEX.fullmatch(proof["receipt_sha256"])):
                verified.append(d)
        if len(verified) >= keep:
            retained = verified[:keep]
            protected.update(d["id"] for d in retained)
            evidence[role] = retained
    eligible = []
    for d in candidates:
        retained = evidence.get(d["role"])
        if retained is None or d["id"] in protected:
            continue
        eligible.append({"target": d, "retained_siblings": retained,
            "retained_verified_receipts": {v["id"]: verified_points[v["id"]] for v in retained},
            "cold_restore_required": True})
    eligible.sort(key=lambda d: (d["target"]["stopped_at"], d["target"]["created_name_at"], d["target"]["name"]))
    return {"required_retirements": needed, "eligible_retirements": eligible,
            "historical_equivalence_groups": len({(d["role"],d["image"],d["revision"],d["equivalence_sha256"]) for d in candidates}),
            "historical_candidates": len(candidates), "available_slots": maximum-len(inventory),
            "verified_retained_per_service": {role:len(group) for role,group in evidence.items()},
            "retention_mode": "verified_per_service"}


def choose(rows, *, inventory, maximum, free_slots, now, policy, excluded_ids=(), verified_points=None):
    assessment = assess(rows, inventory=inventory, maximum=maximum, free_slots=free_slots,
                        now=now, policy=policy, excluded_ids=excluded_ids, verified_points=verified_points)
    needed = assessment["required_retirements"]
    batch = policy["maximum_retirements_per_approved_transaction"]
    need(needed <= batch, "BATCH_LIMIT")
    eligible = assessment["eligible_retirements"]
    v2 = policy["schema_version"] == "2.0"
    need(len(eligible) >= needed, "INSUFFICIENT_VERIFIED_HISTORICAL_POINTS" if v2 else "INSUFFICIENT_HISTORICAL_DUPLICATES")
    # Review a bounded cleanup batch even when the next release fits. Never
    # reselect or extend this exact set during execution or resume.
    selected = eligible[:batch if v2 else needed]
    removed = {x["target"]["name"] for x in selected}
    return {"before_names": inventory, "after_names": [n for n in inventory if n not in removed],
            "maximum": maximum, "free_slots_requested": free_slots,
            "retirements": selected, "archive_max_bytes_per_target": policy["maximum_archive_bytes_per_container"],
            "retention_policy_sha256": digest(policy),
            "original_docker_id_recreation_supported": False}


def unexpected_references(value, target, *, allow_historical_inventory):
    """Only exact legacy audit *inventory* fields are eligible exceptions.

    A name, full ID or abbreviated ID in any other JSON field blocks removal,
    including a terminal receipt with an original-container rollback identity.
    """
    tokens = (target["name"], target["id"], target["id"][:12])
    result = []
    def visit(v, path):
        if isinstance(v, dict):
            for k, x in v.items():
                if any(t in str(k) for t in tokens):
                    result.append(".".join(path + ("<key>",)))
                visit(x, path + (str(k),))
        elif isinstance(v, list):
            for x in v:
                visit(x, path + ("[]",))
        elif isinstance(v, str) and any(t in v for t in tokens):
            field = ".".join(path)
            if not (allow_historical_inventory and field in HISTORICAL_FIELDS and v == target["name"]):
                result.append(field)
    visit(value, ())
    return result


RESERVATION_FIELDS = frozenset({"schema_version", "maximum_stopped_rollback_containers",
    "maximum_increase_per_transaction", "minimum_docker_free_bytes", "minimum_archive_free_bytes",
    "exact_authenticated_owner_approval_required", "preserve_all_containers_images_volumes",
    "prefer_existing_duplicate_archival"})

def validate_reservation_policy(policy):
    need(isinstance(policy, dict) and set(policy) == RESERVATION_FIELDS
         and policy["schema_version"] == "1.0", "RESERVATION_POLICY_SCHEMA")
    for key, lo, hi in (("maximum_stopped_rollback_containers", 1, 100),
                        ("maximum_increase_per_transaction", 1, 6),
                        ("minimum_docker_free_bytes", 2**30, 100*2**30),
                        ("minimum_archive_free_bytes", 2**30, 100*2**30)):
        need(type(policy[key]) is int and lo <= policy[key] <= hi, "RESERVATION_POLICY_BOUNDS")
    need(all(policy[k] is True for k in ("exact_authenticated_owner_approval_required",
         "preserve_all_containers_images_volumes", "prefer_existing_duplicate_archival")),
         "RESERVATION_POLICY_SAFETY")
    return dict(policy)

def reserve_capacity(desired, *, inventory_count, free_slots, policy):
    """A minimum positive reservation only; never select a container to delete."""
    policy = validate_reservation_policy(policy)
    maximum = desired.get("max_stopped_rollback_containers")
    need(type(maximum) is int and 0 < maximum <= 100
         and type(inventory_count) is int and 0 <= inventory_count <= maximum
         and type(free_slots) is int and 1 <= free_slots <= 6, "RESERVATION_INVENTORY")
    after = inventory_count + free_slots
    need(0 < after - maximum <= policy["maximum_increase_per_transaction"]
         and after <= policy["maximum_stopped_rollback_containers"], "RESERVATION_CEILING_OR_UNNEEDED")
    return {**desired, "max_stopped_rollback_containers": after}


# Source-continuity is a reusable, read-only release gate. It does not create
# an approval, rewrite Git refs, update a Root receipt, or alter release scope.
SOURCE_CONTINUITY_CONTROL_PATHS = frozenset({
    '.github/workflows/validate.yml',
    'config/release-manager-policy.json',
    'config/production-desired-state.json',
    'tools/parallel_development_install.py',
    'tools/manual_release_scope.py',
    'tools/pmv4_e_ci_refresh.py',
    'tools/pmv4_e_source_scope_guard.py',
    'tools/pmv4_host_release_guard.py',
})


def verify_source_continuity(
    original, remote_head, *, git, checked_remote, protected_paths, verify_ci,
    maximum_new_commits=1000,
):
    """Admit only signed descendants without integrated protected-main edits.

    The actor, target and source bytes remain bound to the original review.
    Audit protected main's first-parent history, including merge resolution
    changes and later reverts. Feature-branch-only edits that never became
    part of protected main are not operational source changes. Exact immutable
    source hashes, signed CI and remote-head verification remain mandatory.
    """
    need(isinstance(original, str) and SHA.fullmatch(original) is not None
         and isinstance(remote_head, str) and SHA.fullmatch(remote_head) is not None
         and isinstance(protected_paths, (set, frozenset, tuple, list))
         and bool(protected_paths)
         and all(isinstance(x, str) and x and not x.startswith('/')
                 and '\n' not in x and '..' not in x.split('/') for x in protected_paths),
         'SOURCE_CONTINUITY_INPUTS')
    need(type(maximum_new_commits) is int and 1 <= maximum_new_commits <= 1000,
         'SOURCE_CONTINUITY_BOUNDS')
    required = frozenset(protected_paths) | SOURCE_CONTINUITY_CONTROL_PATHS
    if remote_head != original:
        git('merge-base', '--is-ancestor', original, remote_head)
        count = git('rev-list', '--count', original + '..' + remote_head).decode().strip()
        need(count.isascii() and count.isdecimal() and
             0 < int(count) <= maximum_new_commits,
             'SOURCE_CONTINUITY_HISTORY_BOUND')
        paths = git('log', '--format=', '--name-only', '--no-renames', '--first-parent',
                    '--diff-merges=first-parent', original + '..' + remote_head).decode()
        changed = set(paths.splitlines()) - {''}
        need(len(changed) <= 10000 and all(not p.startswith('/')
             and '\n' not in p and '..' not in p.split('/') for p in changed),
             'SOURCE_CONTINUITY_PATH_BOUNDS')
        need(not changed.intersection(required),
             'SOURCE_CONTINUITY_REVIEWED_FILES_CHANGED')
        ci = verify_ci(remote_head)
        need(type(ci) is dict and ci.get('candidate_sha') == remote_head
             and ci.get('protected_main') == remote_head
             and ci.get('protected_main_ancestor') is True
             and ci.get('required_ci_passed') is True,
             'SOURCE_CONTINUITY_PROTECTED_CI')
    need(checked_remote() == remote_head, 'SOURCE_CONTINUITY_MAIN_CHANGED')
    return {'status': 'exact_source_continuity_verified',
            'original': original, 'verified_main': remote_head,
            'reviewed_source_unchanged': True}
