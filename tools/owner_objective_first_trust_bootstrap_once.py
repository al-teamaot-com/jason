#!/usr/bin/env python3
"""One-use, independently authenticated Root handoff for original signed Teams first trust.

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

ROOT_ENTRY = Path("/usr/local/lib/jason/owner-objective/first-trust-bootstrap-once.py")
INSTALLED_ANCHOR = Path("/usr/local/lib/jason/owner-objective/anchor/tools/owner_objective_maintenance_anchor.py")
STAGE_BASE = Path("/usr/local/lib/jason/owner-objective")
SOURCE_REPO = Path("/home/al/.local/lib/jason/engineering-source-repo")
SOURCE_NAME = "tools/owner_objective_first_trust_bootstrap_once.py"
HEX40 = re.compile(r"[0-9a-f]{40}\Z")
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
APPROVAL = re.compile(r"planapproval-(?:objective-)?[0-9a-f]{32}\Z")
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
    cfg, store, ports = anchor.context(p, pins)
    need("approval-infrastructure" in cfg["operations"],
         "ORIGINAL_APPROVAL_COMPONENT")
    reviewed = store.reviewed_offer(signed.COMPONENT)
    need(isinstance(reviewed, dict)
         and isinstance(reviewed.get("scope"), dict)
         and reviewed["scope"].get("source_sha") == candidate
         and reviewed["scope"].get("reviewed_sha") == candidate
         and p.hash_bytes(p.canonical(reviewed["scope"])) == scope_sha256,
         "ORIGINAL_REGISTERED_TEAMS_REVIEW")
    published = json.loads(install.read(
        p.INITIAL_ANCHOR_OFFER, 0, 0o444,
        maximum=p.INITIAL_ANCHOR_OFFER_MAX_BYTES))
    need(published.get("scope") == reviewed["scope"]
         and published.get("scope_sha256") == scope_sha256
         and published.get("action_id") == p.INITIAL_ANCHOR_ACTION
         and published.get("scope_schema_id") == p.INITIAL_ANCHOR_SCHEMA
         and published.get("candidate_sha") == candidate
         and published.get("reviewed_sha") == candidate,
         "ORIGINAL_IMMUTABLE_ROOT_OFFER")
    # The original Root worker has already retained an exact native claim.
    # Authenticate that signed claim BEFORE inspecting the before-state; it
    # is the sole new plan that cannot authorize a change to its own scope.
    path = store._plan(approval_id) / "verified-decision.json"
    retained = store._read(path)
    need(type(retained.get("signed_envelope")) is dict,
         "ORIGINAL_SIGNED_GATEWAY_MISSING")
    original, outcome = store.historical_native_claim(
        approval_id=approval_id, step_index=0,
        signed_envelope=retained["signed_envelope"],
        authenticator=ports["authenticator"],
        allowed_machine_identities=ports["allowed_machine_identities"])
    need(outcome is None and isinstance(original, dict)
         and isinstance(original.get("step_material"), dict),
         "ORIGINAL_ROOT_CLAIM_ALREADY_TERMINAL")
    step = original["step_material"]
    args = step.get("arguments")
    need(isinstance(args, dict)
         and step.get("capability_name") == signed.CONTRACT[0]
         and step.get("capability_version") == signed.CONTRACT[1]
         and args.get("component_id") == signed.COMPONENT
         and args.get("candidate_sha") == candidate
         and args.get("scope_sha256") == scope_sha256
         and args.get("manifest_sha256") == published.get("manifest_sha256")
         and args.get("rollback_sha") == published.get("rollback_sha")
         and args.get("action_id") == p.INITIAL_ANCHOR_ACTION
         and args.get("scope_schema_id") == p.INITIAL_ANCHOR_SCHEMA,
         "ORIGINAL_EXACT_SIGNED_CLAIM_SCOPE")
    from tools.scoped_backport_coordinated import teams_reference
    pinned_reference = reference_fields(teams_reference(
        original, capability=step["capability_name"],
        version=step["capability_version"],
        arguments={k: v for k, v in args.items()
                   if k != "native_profile_sha256"}))
    need(pinned_reference["approval_id"] == approval_id,
         "ORIGINAL_APPROVAL_NOT_BOUND")
    operator = install.InitialAnchorHost(source_plan, candidate, candidate)
    operator._initial_root_claim = dict(
        reference=pinned_reference, scope_sha256=scope_sha256,
        manifest_sha256=args["manifest_sha256"])
    with operator.lock():
        current = operator.inspect()
    need(current.digest == scope_sha256, "CURRENT_SCOPE_CHANGED")
    offer = p.initial_anchor_offer(current)
    need(install.read(p.INITIAL_ANCHOR_OFFER, 0, 0o444,
                      maximum=p.INITIAL_ANCHOR_OFFER_MAX_BYTES)
         == p.canonical(offer), "ORIGINAL_IMMUTABLE_ROOT_OFFER")
    profile = signed.reviewed_profile(current)
    need(reviewed.get("scope") == current.scope()
         and reviewed.get("profile") == profile.material()
         and reviewed.get("profile_sha256") == profile.sha256,
         "ORIGINAL_REGISTERED_TEAMS_REVIEW")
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
    # Reconstruct source, current before-state and the same signed original
    # claim after authentication. A refreshed offer cannot reuse old consent.
    again = original_claim(runtime, candidate=candidate,
                           scope_sha256=scope_sha256, approval_id=approval_id)
    need(again[3] == body, "ORIGINAL_TEAMS_CLAIM_CHANGED")
    # The fixed original launcher needs the COMPLETE verified Root pin
    # inventory to authenticate the existing Teams signer and Root store.
    # A schema marker alone is not an independent Root trust document.
    root_pins, installed_plan = anchor.verify_anchor()
    need(type(root_pins) is dict and root_pins.get("schema_version") == "1.0"
         and isinstance(root_pins.get("files_sha256"), dict)
         and installed_plan.ANCHOR == p.ANCHOR,
         "ORIGINAL_ROOT_PINNED_CLOSURE_REQUIRED")
    install = runtime[0]
    with anchor.exclusive(p):
        current_pins, checked_plan = anchor.verify_anchor()
        need(current_pins == root_pins and checked_plan.ANCHOR == p.ANCHOR,
             "ORIGINAL_ROOT_PINS_CHANGED")
        # The existing fixed Root transaction owns all release writes, journal
        # pause/restart, rollback and terminal receipt. This code adds only the
        # one-use signed handoff to its original channel, no generic executor.
        if os.path.lexists(p.ANCHOR_HANDOFF):
            # A lost response before the original intent is retained may
            # resume only the byte-identical first handoff, never a new vote.
            need(install.read(p.ANCHOR_HANDOFF, 0, 0o400) == p.canonical(body),
                 "FOREIGN_OR_CHANGED_ROOT_HANDOFF")
        else:
            install.write_root(p.ANCHOR_HANDOFF, None, p.canonical(body), 0o400)
        return host.dispatch_initial_teams_handoff(p, current_pins, body)



def recover(runtime, candidate, scope_sha256, approval_id):
    """Recover ONLY an already durably consumed original Teams Root intent."""
    install, p, anchor, signed, host, reference_fields = runtime
    need(APPROVAL.fullmatch(approval_id) is not None
         and HEX64.fullmatch(scope_sha256) is not None,
         "EXACT_RECOVERY_ARGUMENTS")
    path = p.LEDGER / (approval_id + ".initial-teams-consumed.json")
    row = json.loads(install.read(path, 0, 0o400, maximum=16_000_000))
    prior, reference = signed.restore_teams_initial_anchor_intent(row)
    need(prior.source_sha == prior.reviewed_sha == candidate
         and prior.digest == scope_sha256
         and reference_fields(reference)["approval_id"] == approval_id,
         "ORIGINAL_CONSUMED_SIGNED_INTENT_CHANGED")
    signed.sealed_initial_source_recovery(
        candidate_sha=candidate, reviewed_sha=candidate,
        scope_sha256=scope_sha256, approval_id=approval_id)
    with anchor.exclusive(p):
        pins, original = anchor.verify_anchor()
        need(pins.get("schema_version") in ("1.0", "3.0")
             and original.ANCHOR == p.ANCHOR,
             "ORIGINAL_ROOT_RECOVERY_ANCHOR_CHANGED")
        body = json.loads(install.read(p.ANCHOR_HANDOFF, 0, 0o400))
        need(body == {"scope_sha256":scope_sha256,
                      "reference":reference},
             "ORIGINAL_ROOT_HANDOFF_CHANGED")
        return host.dispatch_initial_teams_handoff(p, pins, body)

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--scope", required=True)
    parser.add_argument("--approval-id")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--inspect", action="store_true")
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--recover", action="store_true")
    args = parser.parse_args(argv)
    need(HEX40.fullmatch(args.candidate) is not None
         and HEX64.fullmatch(args.scope) is not None, "EXACT_SOURCE_AND_SCOPE")
    if args.apply or args.recover:
        need(args.approval_id is not None, "ORIGINAL_TEAMS_APPROVAL_REQUIRED")
    else:
        need(args.approval_id is None, "INSPECT_NEVER_USES_APPROVAL")
    runtime = root_source(args.candidate, recovery=args.recover)
    if args.recover:
        outcome = recover(runtime, args.candidate, args.scope, args.approval_id)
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
        print(json.dumps({"status":"reviewed_not_activated",
                          "scope_sha256":plan.digest,
                          "candidate_sha":plan.source_sha,
                          "signed_teams_required":True,
                          "activation":False}, sort_keys=True))
        return
    from tools.scoped_backport_four_unit_drift_reconcile import owner_sign_in
    result = execute(runtime, args.candidate, args.scope, args.approval_id,
                     owner_auth=owner_sign_in)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
