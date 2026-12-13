#!/usr/bin/env python3
"""One-use independently authenticated Root handoff for signed Owner first trust.

This is an inert source artifact until an authorized administrator seals the
exact protected-main byte image at ROOT_ENTRY. It neither issues approval nor
installs itself. It reuses the existing Root objective store, signed gateway,
installer, journal, and rollback. No operator-supplied executable or policy.
"""
from __future__ import annotations

import argparse
import importlib.util
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time

ROOT_ENTRY = Path("/usr/local/lib/jason/owner-objective/first-trust-bootstrap-once.py")
INSTALLED_ANCHOR = Path("/usr/local/lib/jason/owner-objective/anchor/tools/owner_objective_maintenance_anchor.py")
STAGE_BASE = Path("/usr/local/lib/jason/owner-objective")
SOURCE_REPO = Path("/home/al/.local/lib/jason/engineering-source-repo")
SOURCE_NAME = "tools/owner_objective_first_trust_bootstrap_once.py"
HEX40 = re.compile(r"[0-9a-f]{40}\Z")
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
APPROVAL = re.compile(r"planapproval-(?:objective-)?[0-9a-f]{32}\Z")
MCP_APPROVAL = re.compile(r"owner-mcp-[0-9a-f]{32}\Z")
STAGED_FILE_COUNT = 51


def need(value, code):
    if not value:
        raise PermissionError("ROOT_FIRST_TRUST_BOOTSTRAP_" + code)


def guarded_file(path, *, mode=0o444):
    meta = path.lstat()
    need(stat.S_ISREG(meta.st_mode) and meta.st_uid == meta.st_gid == 0
         and meta.st_nlink == 1 and stat.S_IMODE(meta.st_mode) == mode
         and 0 < meta.st_size <= 1_000_000, "ROOT_FILE_CUSTODY")
    data = path.read_bytes()
    need(len(data) == meta.st_size and path.lstat() == meta,
         "ROOT_FILE_CHANGED")
    return data


def guarded_parent(path):
    for item in (path, *path.parents):
        if item == Path("/"):
            break
        meta = item.lstat()
        need(stat.S_ISDIR(meta.st_mode) and meta.st_uid == meta.st_gid == 0
             and meta.st_mode & 0o022 == 0,
             "ROOT_PARENT_CUSTODY")


def git_blob(revision, name):
    need(HEX40.fullmatch(revision) is not None
         and name.startswith(("tools/", "implementation/"))
         and ".." not in Path(name).parts,
         "SOURCE_SELECTOR")
    result = subprocess.run(
        ["/usr/bin/git", "-c", "safe.directory=" + str(SOURCE_REPO),
         "-C", str(SOURCE_REPO), "cat-file", "blob", revision + ":" + name],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20,
        env={"PATH": "/usr/bin:/bin", "GIT_CONFIG_GLOBAL": "/dev/null",
             "GIT_CONFIG_NOSYSTEM": "1", "GIT_NO_REPLACE_OBJECTS": "1",
             "GIT_TERMINAL_PROMPT": "0"}, check=False)
    need(result.returncode == 0 and len(result.stdout) <= 1_000_000,
         "PROTECTED_SOURCE_BLOB")
    return result.stdout


def require_protected_main(candidate):
    need(HEX40.fullmatch(candidate) is not None, "PROTECTED_MAIN_SOURCE")
    remote = subprocess.run(
        ["/usr/bin/git", "ls-remote",
         "https://github.com/al-teamaot-com/jason.git", "refs/heads/main"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
        env={"PATH": "/usr/bin:/bin", "GIT_CONFIG_GLOBAL": "/dev/null",
             "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"},
        check=False)
    need(remote.returncode == 0
         and remote.stdout == (candidate + "\trefs/heads/main\n").encode(),
         "PROTECTED_MAIN_CHANGED_OR_UNAVAILABLE")



def pin_original_approval_modules(pins):
    """Load only exact Root-pinned V1 approval authority, never staged copies."""
    import tools
    members = (
        "pmv4_teams_objective_admission",
        "pmv4_teams_objective_store",
        "owner_objective_root_worker",
    )
    expected = pins.get("files_sha256")
    need(type(expected) is dict, "ORIGINAL_ROOT_PINS")
    for name in members:
        rel = "tools/" + name + ".py"
        path = INSTALLED_ANCHOR.parent / (name + ".py")
        need(type(expected.get(rel)) is str
             and HEX64.fullmatch(expected[rel]) is not None,
             "ORIGINAL_ROOT_APPROVAL_MEMBER_UNPINNED")
        need(__import__("hashlib").sha256(guarded_file(path)).hexdigest()
             == expected[rel], "ORIGINAL_ROOT_APPROVAL_MEMBER_CHANGED")
        fullname = "tools." + name
        # Existing stage imports must never be silently reused. Their source
        # has no independent live authority until after first trust.
        prior = sys.modules.get(fullname)
        need(prior is None or Path(prior.__file__) == path,
             "STAGED_APPROVAL_MODULE_ALREADY_LOADED")
        spec = importlib.util.spec_from_file_location(fullname, path)
        need(spec is not None and spec.loader is not None,
             "ORIGINAL_APPROVAL_LOADER")
        module = importlib.util.module_from_spec(spec)
        sys.modules[fullname] = module
        try:
            spec.loader.exec_module(module)
        except BaseException:
            if prior is None:
                sys.modules.pop(fullname, None)
            else:
                sys.modules[fullname] = prior
            raise
        setattr(tools, name, module)
        need(Path(module.__file__) == path,
             "ORIGINAL_ROOT_APPROVAL_PROVENANCE")

def root_source(candidate, *, recovery=False):
    """Check the complete independently staged closure before importing it."""
    need(os.getuid() == os.geteuid() == 0
         and sys.flags.isolated and sys.dont_write_bytecode,
         "ISOLATED_ROOT_ONLY")
    need(Path(__file__) == ROOT_ENTRY
         and Path(__file__).resolve() == ROOT_ENTRY, "FIXED_ROOT_ENTRY")
    if not recovery:
        require_protected_main(candidate)
    guarded_parent(ROOT_ENTRY.parent)
    need(guarded_file(ROOT_ENTRY) == git_blob(candidate, SOURCE_NAME),
         "ENTRY_NOT_PROTECTED_SOURCE")
    stage = STAGE_BASE / ("first-trust-stage-" + candidate[:12])
    guarded_parent(stage)
    nodes = tuple(stage.rglob("*"))
    need(all(not x.is_symlink() and (x.is_dir() or x.is_file())
             for x in nodes), "SEALED_SOURCE_NODE")
    inventory = sorted(x for x in nodes if x.is_file())
    need(len(inventory) == STAGED_FILE_COUNT
         and all(x.relative_to(stage).parts[0] in ("tools", "implementation")
                 for x in inventory),
         "SEALED_SOURCE_INVENTORY")
    for path in inventory:
        guarded_parent(path.parent)
        name = path.relative_to(stage).as_posix()
        need(guarded_file(path) == git_blob(candidate, name),
             "SEALED_SOURCE_BYTES")
    sys.path.insert(0, str(stage))
    from tools import owner_objective_current_install as installer
    from tools import owner_objective_current_install_plan as plan
    # Prove the ORIGINAL installed V1 trust root before importing any approval
    # store, worker or signer. The staged Root store is uninstalled and must
    # never become approval authority by virtue of its Git source hash alone.
    guarded_parent(INSTALLED_ANCHOR.parent)
    guarded_file(INSTALLED_ANCHOR)
    spec = importlib.util.spec_from_file_location(
        "jason_original_root_bootstrap_anchor", INSTALLED_ANCHOR)
    need(spec is not None and spec.loader is not None, "FIXED_ROOT_ANCHOR_LOADER")
    anchor = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(anchor)
    original_pins, _ = anchor.verify_anchor()
    need(original_pins.get("schema_version") in
         (("1.0", "3.0") if recovery else ("1.0",)),
         "ORIGINAL_ROOT_ANCHOR_REQUIRED")
    pin_original_approval_modules(original_pins)
    if not recovery:
        installer.verify_bundle(candidate, candidate, initial_anchor=True)
    # These imports must bind to the original independently pinned approval
    # store, signer and worker. The reviewed stage provides only the exact
    # new first-trust plan/host, not a substitute Root authority.
    from tools import owner_objective_initial_anchor_teams as signed
    from tools import owner_objective_initial_anchor_teams_host as host
    from tools.owner_objective_authority_enrollment import reference_fields
    return installer, plan, anchor, signed, host, reference_fields


def original_claim(runtime, *, candidate, scope_sha256, approval_id):
    """Read the existing canonical signed Teams decision; never create one."""
    install, p, anchor, signed, host, reference_fields = runtime
    need(HEX64.fullmatch(scope_sha256) is not None
         and APPROVAL.fullmatch(approval_id) is not None, "EXACT_ARGUMENTS")
    signed.require_installed_signed_teams_only_channel()
    pins, rooted = anchor.verify_anchor()
    need(pins.get("schema_version") == "1.0",
         "PREDECESSOR_SCHEMA1_REQUIRED")
    need(rooted.ANCHOR == p.ANCHOR, "ORIGINAL_ROOT_ANCHOR")
    source_plan = install.verify_bundle(candidate, candidate,
                                        initial_anchor=True)
    operator = install.InitialAnchorHost(source_plan, candidate, candidate)
    with operator.lock():
        current = operator.inspect()
    need(current.digest == scope_sha256, "CURRENT_SCOPE_CHANGED")
    offer = p.initial_anchor_offer(current)
    need(install.read(p.INITIAL_ANCHOR_OFFER, 0, 0o444,
                      maximum=p.INITIAL_ANCHOR_OFFER_MAX_BYTES)
         == p.canonical(offer), "ORIGINAL_IMMUTABLE_ROOT_OFFER")
    cfg, store, ports = anchor.context(p, pins)
    need("approval-infrastructure" in cfg["operations"],
         "ORIGINAL_APPROVAL_COMPONENT")
    reviewed = store.reviewed_offer(signed.COMPONENT)
    profile = signed.reviewed_profile(current)
    need(isinstance(reviewed, dict)
         and reviewed.get("scope") == current.scope()
         and reviewed.get("profile") == profile.material()
         and reviewed.get("profile_sha256") == profile.sha256,
         "ORIGINAL_REGISTERED_TEAMS_REVIEW")
    path = store._plan(approval_id) / "verified-decision.json"
    retained = store._read(path)
    need(type(retained.get("signed_envelope")) is dict,
         "ORIGINAL_SIGNED_GATEWAY_MISSING")
    ports = dict(ports, registered_profiles=(profile,),
                 allowed_components=frozenset({signed.COMPONENT}))
    claim = signed.retained_original_claim(
        plan=current, store=store, approval_id=approval_id,
        signed_envelope=retained["signed_envelope"],
        authenticator=ports["authenticator"],
        allowed_machine_identities=ports["allowed_machine_identities"],
        owner_policy_bytes=install.read(p.OWNER_POLICY, 0, 0o444),
        current_owner_identity=ports["current_owner_identity"],
        registered_profiles=ports["registered_profiles"])
    reference = reference_fields(claim)
    need(reference["approval_id"] == approval_id,
         "ORIGINAL_APPROVAL_NOT_BOUND")
    return p, anchor, host, dict(scope_sha256=scope_sha256, reference=reference)


def original_receipts_only(runtime, body):
    """Read-only classification; never drain, alter or authorize a packet."""
    install, p, anchor, _, _, reference_fields = runtime
    pins, checked = anchor.verify_anchor()
    need(checked.ANCHOR == p.ANCHOR, "ORIGINAL_ROOT_ANCHOR_CHANGED")
    _, store, ports = anchor.context(p, pins)
    approval_id = body["reference"]["approval_id"]
    envelope = store._read(store._plan(approval_id) / "verified-decision.json")["signed_envelope"]
    claim, outcome = store.historical_native_claim(approval_id=approval_id, step_index=0,
        signed_envelope=envelope, authenticator=ports["authenticator"],
        allowed_machine_identities=ports["allowed_machine_identities"])
    reference = reference_fields({key: claim[key] for key in (
        "approval_id", "plan_fingerprint", "step_index", "claim_id", "owner_evidence_sha256")})
    need(outcome is None and reference == body["reference"]
         and claim["step_material"]["arguments"]["scope_sha256"] == body["scope_sha256"],
         "ORIGINAL_TEAMS_CLAIM_CHANGED")
    packets = tuple((p.SPOOL / "requests").iterdir())
    need(len(packets) <= 128, "ORIGINAL_RECEIPT_QUEUE_OVER_LIMIT")
    for path in packets:
        try:
            raw = install.read(path, 1000, 0o600, maximum=196608, fixed_read=True)
        except FileNotFoundError:
            # The ordinary worker may finish after this read-only listing.
            # Never hide an extant/replaced entry or any custody/read error.
            if os.path.lexists(path):
                raise
            continue
        need(path.name == sha256(raw).hexdigest() + ".json", "ORIGINAL_RECEIPT_PACKET_CHANGED")
        packet = json.loads(raw)
        if (type(packet) is not dict or set(packet) != {
                "schema_version", "operation", "approval_id", "step_index",
                "signed_envelope", "observation_id"}
                or packet.get("schema_version") != "1.0" or packet.get("operation") != "receipt"
                or packet.get("approval_id") != approval_id or type(packet.get("step_index")) is not int
                or packet["step_index"] != 0 or packet.get("signed_envelope") != envelope
                or not isinstance(packet.get("observation_id"), str)
                or re.fullmatch(r"[0-9a-f]{32}", packet["observation_id"]) is None):
            return False
    return not any((p.SPOOL / "staging").iterdir())


def mcp_claim(runtime, *, candidate, scope_sha256, approval_id):
    """Independently check Root policy, offer and signed Entra Owner proof before login."""
    install, p, anchor, _, _, _ = runtime
    need(MCP_APPROVAL.fullmatch(approval_id) is not None
         and HEX64.fullmatch(scope_sha256) is not None,
         "EXACT_MCP_APPROVAL_ARGUMENTS")
    pins, original = anchor.verify_anchor()
    need(pins.get("schema_version") == "1.0" and original.ANCHOR == p.ANCHOR,
         "ORIGINAL_ROOT_ANCHOR")
    sealed = install.verify_bundle(candidate, candidate, initial_anchor=True)
    operator = install.InitialAnchorHost(sealed, candidate, candidate)
    with operator.lock():
        plan = operator.inspect()
        need(plan.digest == scope_sha256, "CURRENT_SCOPE_CHANGED")
        policy = json.loads(install.read(
            Path("/etc/jason-owner-release/normal-release-policy/deployment.json"),
            0, 0o644, maximum=4096))
        need(policy == {"schema_version":"1.0", "production_freeze":False,
                        "release_approval_channel":"legacy_oauth_owner"},
             "OWNER_OAUTH_ROOT_POLICY_REQUIRED")
        offer = p.canonical(p.initial_anchor_offer(plan))
        need(install.read(p.INITIAL_ANCHOR_OFFER, 0, 0o444,
                          maximum=p.INITIAL_ANCHOR_OFFER_MAX_BYTES) == offer,
             "OWNER_OAUTH_ORIGINAL_OFFER")
        envelope = json.loads(install.read(
            p.initial_anchor_receipt_path(plan.digest, approval_id),
            1000, 0o600, maximum=32768))
        signed = p.validate_initial_anchor_receipt(plan, envelope)
        consumed = {path.name.removesuffix(".initial-consumed.json")
                    for path in p.LEDGER.glob("owner-mcp-*.initial-consumed.json")}
        operator._verify_proof(plan, signed,
                               at=datetime.now(timezone.utc), consumed_ids=consumed)
    return operator, plan


def execute_mcp(runtime, candidate, scope_sha256, approval_id, *, owner_auth):
    """Use the existing signed one-use Root transaction, never a Teams claim."""
    operator, plan = mcp_claim(runtime, candidate=candidate,
                               scope_sha256=scope_sha256, approval_id=approval_id)
    need(sys.stdin.isatty() and sys.stdout.isatty(),
         "OWNER_INTERACTIVE_AUTH_REQUIRED")
    print("ACTION=ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR", flush=True)
    print("SOURCE_SHA=" + candidate, flush=True)
    print("SCOPE_SHA256=" + scope_sha256, flush=True)
    print("ENTRA_SIGNED_OWNER_APPROVAL=" + approval_id, flush=True)
    owner_auth()
    # Root rechecks the current policy, pinned before-images, fresh signed
    # approval and immutable scope while holding the existing native lock.
    result = operator.apply_initial(plan, approval_id)
    return {"status":result, "scope_sha256":scope_sha256, "owner_mcp":True}


def execute(runtime, candidate, scope_sha256, approval_id, *, owner_auth):
    p, anchor, host, body = original_claim(
        runtime, candidate=candidate, scope_sha256=scope_sha256,
        approval_id=approval_id)
    need(sys.stdin.isatty() and sys.stdout.isatty(),
         "OWNER_INTERACTIVE_AUTH_REQUIRED")
    print("ACTION=ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR", flush=True)
    print("SOURCE_SHA=" + candidate, flush=True)
    print("SCOPE_SHA256=" + scope_sha256, flush=True)
    print("ORIGINAL_SIGNED_TEAMS_APPROVAL=" + approval_id, flush=True)
    owner_auth()  # Existing pinned Entra Owner; no redundant second approval.
    # The locked Teams host rechecks current source, before-images, original
    # signed claim and expiry after authentication. Keep that verification in
    # the native transaction instead of repeating a separate long inspection.
    # No pre-intent transport is published to the incumbent schema1 consumer.
    # The fixed original launcher needs the COMPLETE verified Root pin
    # inventory to authenticate the existing Teams signer and Root store.
    # A schema marker alone is not an independent Root trust document.
    root_pins, installed_plan = anchor.verify_anchor()
    need(type(root_pins) is dict and root_pins.get("schema_version") == "1.0"
         and isinstance(root_pins.get("files_sha256"), dict)
         and installed_plan.ANCHOR == p.ANCHOR,
         "ORIGINAL_ROOT_PINNED_CLOSURE_REQUIRED")
    install = runtime[0]
    # The original native plan reader polls on a short cadence while this
    # approved first-trust claim remains indeterminate. Allow bounded extra
    # quiescence observations without accepting a queued packet or reauthenticating.
    deadline = time.monotonic() + 120
    while True:
        try:
            with anchor.exclusive(p):
                current_pins, checked_plan = anchor.verify_anchor()
                need(current_pins == root_pins and checked_plan.ANCHOR == p.ANCHOR,
                     "ORIGINAL_ROOT_PINS_CHANGED")
                need(not os.path.lexists(p.ANCHOR_HANDOFF),
                     "PREEXISTING_ROOT_HANDOFF_REQUIRES_RECOVERY")
                return host.dispatch_initial_teams_handoff(p, current_pins, body)
        except (BlockingIOError, PermissionError) as exc:
            if (not isinstance(exc, BlockingIOError) and str(exc) not in (
                    "NATIVE_OBJECTIVE_INSTALL_INITIAL_EXISTING_EXECUTOR_IDLE",
                    "NATIVE_OBJECTIVE_INSTALL_INITIAL_BOOTSTRAP_QUEUE_BUSY")):
                raise
            # A periodic original receipt can start the existing executor.
            # Retry only before ANY durable consumption or transport exists;
            # release both native locks so the ordinary worker can drain it.
            paths = (p.ANCHOR_HANDOFF,
                     p.LEDGER / (approval_id + ".initial-teams-consumed.json"),
                     *(p.LEDGER / (scope_sha256 + suffix) for suffix in
                       (".intent.json", ".result.json", ".initial-ready.json")))
            need(not any(os.path.lexists(path) for path in paths),
                 "CONSUMED_ROOT_ATTEMPT_REQUIRES_RECOVERY")
            while True:
                if time.monotonic() >= deadline:
                    raise exc
                # Other observations keep this authenticated invocation waiting.
                # Only the ordinary worker drains them; dispatch still requires
                # the unchanged original claim and an idle, empty native queue.
                receipts_only = original_receipts_only(runtime, body)
                need(install.state(p.UNITS[1]) == "active",
                     "ORIGINAL_EXECUTOR_LISTENER_CHANGED")
                state = install.state(p.UNITS[0])
                need(state in ("inactive", "active", "activating"),
                     "ORIGINAL_EXECUTOR_STATE_CHANGED")
                if (receipts_only and state == "inactive"
                        and not any((p.SPOOL / "requests").iterdir())):
                    break
                time.sleep(1)
            # The same authenticated invocation, never a new card or grant.
            # dispatch revalidates the original signed decision on every try.



def recover(runtime, candidate, scope_sha256, approval_id, *, original_candidate=None,
            owner_auth=None):
    """Recover an already consumed, sealed original claim, never authorize new work."""
    original_candidate = candidate if original_candidate is None else original_candidate
    need(HEX40.fullmatch(original_candidate) is not None, "ORIGINAL_SOURCE_REQUIRED")
    if original_candidate != candidate:
        # A corrected recovery implementation is independently reviewed on
        # protected main. Its source may not replace or re-sign the old action.
        require_protected_main(candidate)
        need(sys.stdin.isatty() and sys.stdout.isatty() and callable(owner_auth),
             "OWNER_INTERACTIVE_AUTH_REQUIRED")
    install, p, anchor, signed, host, reference_fields = runtime
    need(APPROVAL.fullmatch(approval_id) is not None
         and HEX64.fullmatch(scope_sha256) is not None,
         "EXACT_RECOVERY_ARGUMENTS")
    path = p.LEDGER / (approval_id + ".initial-teams-consumed.json")
    row = json.loads(install.read(path, 0, 0o400, maximum=16_000_000))
    prior, reference = signed.restore_teams_initial_anchor_intent(row)
    need(prior.source_sha == prior.reviewed_sha == original_candidate
         and prior.digest == scope_sha256
         and reference_fields(reference)["approval_id"] == approval_id,
         "ORIGINAL_CONSUMED_SIGNED_INTENT_CHANGED")
    signed.sealed_initial_source_recovery(
        candidate_sha=original_candidate, reviewed_sha=original_candidate,
        scope_sha256=scope_sha256, approval_id=approval_id)
    if original_candidate != candidate:
        owner_auth()  # Existing independently pinned Entra Owner; no new grant.
    with anchor.exclusive(p):
        pins, original = anchor.verify_anchor()
        need(pins.get("schema_version") in ("1.0", "3.0")
             and original.ANCHOR == p.ANCHOR,
             "ORIGINAL_ROOT_RECOVERY_ANCHOR_CHANGED")
        body = {"scope_sha256":scope_sha256, "reference":reference}
        if os.path.lexists(p.ANCHOR_HANDOFF):
            need(json.loads(install.read(p.ANCHOR_HANDOFF, 0, 0o400)) == body,
                 "ORIGINAL_ROOT_HANDOFF_CHANGED")
        # A crash can occur after durable consumption but before publication.
        # Only the original consumed transaction may reconstruct its transport,
        # after revalidation and quiescence by the existing recovery host.
        return host.dispatch_initial_teams_handoff(p, pins, body)

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--scope", required=True)
    parser.add_argument("--approval-id")
    parser.add_argument("--original-candidate")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--inspect", action="store_true")
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--recover", action="store_true")
    args = parser.parse_args(argv)
    need(HEX40.fullmatch(args.candidate) is not None
         and HEX64.fullmatch(args.scope) is not None, "EXACT_SOURCE_AND_SCOPE")
    if args.apply or args.recover:
        need(args.approval_id is not None, "ORIGINAL_TEAMS_APPROVAL_REQUIRED")
        need(APPROVAL.fullmatch(args.approval_id) is not None
             or MCP_APPROVAL.fullmatch(args.approval_id) is not None,
             "TRUSTED_SIGNED_OWNER_APPROVAL_REQUIRED")
    else:
        need(args.approval_id is None, "INSPECT_NEVER_USES_APPROVAL")
    need(args.original_candidate is None or args.recover, "ORIGINAL_SOURCE_RECOVERY_ONLY")
    runtime = root_source(args.candidate, recovery=args.recover)
    if args.recover:
        if MCP_APPROVAL.fullmatch(args.approval_id):
            original_candidate = args.original_candidate or args.candidate
            corrected = original_candidate != args.candidate
            if corrected:
                require_protected_main(args.candidate)
                need(sys.stdin.isatty() and sys.stdout.isatty(), "OWNER_INTERACTIVE_AUTH_REQUIRED")
                from tools.scoped_backport_four_unit_drift_reconcile import owner_sign_in
            install, p, _, _, _, _ = runtime
            consumed = p.LEDGER / (args.approval_id + ".initial-consumed.json")
            recorded = json.loads(install.read(consumed, 0, 0o400, maximum=16_000_000))
            original, reference = p.restore_initial_anchor_intent(recorded)
            need(original.digest == args.scope
                 and original.source_sha == original.reviewed_sha == original_candidate
                 and reference["approval_id"] == args.approval_id,
                 "MCP_RECOVERY_RETAINED_SCOPE_REQUIRED")
            if corrected:
                install.verify_bundle(args.candidate, args.candidate, initial_anchor=True)
                sealed = install.verify_bundle(
                    original_candidate, original_candidate, initial_anchor=True,
                    recovery_scope=args.scope, recovery_approval_id=args.approval_id,
                    original_mcp_recovery=True)
            else:
                sealed = install.verify_bundle(args.candidate, args.candidate, initial_anchor=True)
            operator = install.InitialAnchorHost(sealed, original_candidate, original_candidate)
            if corrected:
                owner_sign_in()
                outcome = operator.recover_initial(args.approval_id, unchanged_only=True)
            else:
                outcome = operator.recover_initial(args.approval_id)
            print(json.dumps({"status":outcome, "scope_sha256":args.scope,
                              "owner_mcp":True}, sort_keys=True))
            return
        if args.original_candidate is not None and args.original_candidate != args.candidate:
            from tools.scoped_backport_four_unit_drift_reconcile import owner_sign_in
        else:
            owner_sign_in = None
        outcome = recover(runtime, args.candidate, args.scope, args.approval_id,
                          original_candidate=args.original_candidate,
                          owner_auth=owner_sign_in)
        print(json.dumps(outcome, sort_keys=True))
        return
    if args.inspect:
        install, p, anchor, signed, _, _ = runtime
        sealed = install.verify_bundle(args.candidate, args.candidate,
                                      initial_anchor=True)
        operator = install.InitialAnchorHost(sealed, args.candidate,
                                             args.candidate)
        with operator.lock():
            plan = operator.inspect()
        need(plan.digest == args.scope, "CURRENT_SCOPE_CHANGED")
        effective = json.loads(install.read(
            Path("/etc/jason-owner-release/normal-release-policy/deployment.json"),
            0, 0o644, maximum=4096))
        need(type(effective) is dict
             and effective.get("schema_version") == "1.0"
             and effective.get("production_freeze") is False
             and effective.get("release_approval_channel") in (
                 "legacy_oauth_owner", "signed_teams_owner_only"),
             "ROOT_RELEASE_POLICY_INVALID")
        print(json.dumps({"status":"reviewed_not_activated",
                          "scope_sha256":plan.digest,
                          "candidate_sha":plan.source_sha,
                          "signed_teams_required":(
                              effective["release_approval_channel"] == "signed_teams_owner_only"),
                          "activation":False}, sort_keys=True))
        return
    from tools.scoped_backport_four_unit_drift_reconcile import owner_sign_in
    if MCP_APPROVAL.fullmatch(args.approval_id):
        result = execute_mcp(runtime, args.candidate, args.scope,
                             args.approval_id, owner_auth=owner_sign_in)
    else:
        result = execute(runtime, args.candidate, args.scope, args.approval_id,
                         owner_auth=owner_sign_in)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
