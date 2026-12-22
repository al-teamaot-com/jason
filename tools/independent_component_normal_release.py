#!/usr/bin/env python3
"""Retired-freeze, signed-Teams adaptation of the installed independent component.

Uses the original Root-pinned component controller's validation and transaction
primitives. This source is inert until separately pinned to Root and admitted
through the existing original signed-Teams native action. It never signs a vote.
"""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import fcntl
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Callable, Mapping

from tools import independent_component_release as original
from tools.independent_component_host_adapter import IndependentComponentHost

ROOT_MODULE = Path(
    "/usr/local/lib/jason/owner-objective/trusted/tools/"
    "independent_component_normal_release.py")
NORMAL_POLICY = Path("/etc/jason-owner-release/normal-release-policy/deployment.json")
RETIREMENT = Path(
    "/etc/jason-owner-release/normal-release-policy/production-freeze-retirement.json")
REFERENCE_FIELDS = {
    "approval_id", "plan_fingerprint", "step_index", "claim_id",
    "owner_evidence_sha256",
}
NORMAL_FIELDS = (original.RELEASE_FIELDS - {"freeze_sha256"}) | {
    "release_policy_sha256"}


def need(value: bool, code: str) -> None:
    if not value:
        raise original.ComponentReleaseDenied("COMPONENT_NORMAL_" + code)


def manifest_valid(manifest: Mapping[str, Any]) -> None:
    """Keep every original component restriction, changing only policy model."""
    original._exact_fields(manifest, NORMAL_FIELDS, "COMPONENT_NORMAL_FIELDS")
    need(manifest.get("schema_version") == "2.0", "SCHEMA")
    old = dict(manifest)
    old["schema_version"] = "1.0"
    old["freeze_sha256"] = old.pop("release_policy_sha256")
    original.validate_manifest(old)
    need(original._digest(manifest["release_policy_sha256"]), "POLICY_DIGEST")


def policy_bytes(*, production: bool, root: Path) -> bytes:
    path = NORMAL_POLICY if production else root / "control/normal-release-policy.json"
    if production:
        need(path.is_file() and not path.is_symlink(), "POLICY_FILE")
    raw = original.trusted_file(path, production=production, max_bytes=4096,
                                allowed_uid=0, allow_owner_write=True)
    doc = original._load_json(raw)
    need(set(doc) == {"schema_version", "production_freeze", "release_approval_channel"}
         and doc["schema_version"] == "1.0"
         and doc["production_freeze"] is False
         and doc["release_approval_channel"] == "signed_teams_owner_only", "ROOT_POLICY")
    if production:
        # Signed retirement already occurred. Do not create its obsolete marker.
        proof = original._load_json(original.trusted_file(
            RETIREMENT, production=True, max_bytes=4096,
            allowed_uid=0, allow_owner_write=True))
        need(proof.get("schema_version") == "1.0"
             and proof.get("authorization") == "retire_global_production_freeze_only"
             and proof.get("exact_release_approval_required") is True
             and proof.get("standing_authority") is False
             and original._digest(proof.get("original_freeze_sha256"))
             and not original.PMV3_FREEZE.exists()
             and not original.PMV3_FREEZE.is_symlink(), "RETIREMENT")
    return raw


class NormalComponentHost(IndependentComponentHost):
    """Same host lock and scoped Compose, new Root policy readback only."""

    @contextmanager
    def freeze_transaction(self, expected: str):
        # Method kept for existing controller callback compatibility. No global
        # freeze is set, removed, re-created, or temporarily bypassed.
        root = self.profile_path.parent.parent
        before = policy_bytes(production=self.production, root=root)
        need(sha256(before).hexdigest() == expected, "HOST_POLICY_DRIFT")
        try:
            yield
        finally:
            need(policy_bytes(production=self.production, root=root) == before,
                 "HOST_POLICY_CHANGED")


    def verify_component(self, bundle, manifest):
        """Compare actual container state with the already validated Compose."""
        if bundle is None:
            return self.observe(str(manifest["compose_project"])) is None
        release = original._load_json(original.trusted_file(
            bundle / "manifest.json", production=self.production))
        (original.validate_manifest if release.get("schema_version") == "1.0"
         else manifest_valid)(release)
        desired = self._compose(bundle, release, apply=None)
        service = desired["services"][release["compose_service"]]
        profile = self._profile(release["component_id"])
        identifiers = self._run([
            "/usr/bin/docker", "ps", "-a", "--filter",
            "label=com.docker.compose.project=" + release["compose_project"],
            "--format", "{{.ID}}"]).splitlines()
        need(len(identifiers) == 1 and identifiers[0], "LIVE_CONTAINER_COUNT")
        try:
            rows = json.loads(self._run(["/usr/bin/docker", "inspect", identifiers[0]]))
            need(isinstance(rows, list) and len(rows) == 1, "LIVE_CONTAINER_READBACK")
            actual = rows[0]
            config, host = actual["Config"], actual["HostConfig"]
            state, labels = actual["State"], config["Labels"]
            need(actual["Image"] == release["image_digest"]
                 and labels.get("com.docker.compose.project") == release["compose_project"]
                 and labels.get("com.docker.compose.service") == release["compose_service"]
                 and state["Running"] is True
                 and (state.get("Health") or {}).get("Status", "none") in ("healthy", "none"),
                 "LIVE_IMAGE_OR_HEALTH")
            expected_mounts = {v["target"]: (v["source"], not v.get("read_only", False))
                               for v in service["volumes"]}
            mounts = actual["Mounts"]
            observed_mounts = {v["Destination"]: (v["Source"], v["RW"])
                               for v in mounts if v["Type"] == "bind"}
            need(observed_mounts == expected_mounts
                 and len(mounts) == len(expected_mounts)
                 and set(actual["NetworkSettings"]["Networks"]) == {profile["network"]},
                 "LIVE_MOUNTS_OR_NETWORK")
            def normalized_security(values):
                return {"no-new-privileges:true" if value == "no-new-privileges" else value
                        for value in values}
            security = normalized_security(host.get("SecurityOpt") or [])
            expected_security = normalized_security(service.get("security_opt") or [])
            need(config["User"] == "1000:1000"
                 and host["ReadonlyRootfs"] is True
                 and host.get("Privileged") is False
                 and set(host.get("CapDrop") or []) == {"ALL"}
                 and not host.get("CapAdd")
                 and security == expected_security
                 and "no-new-privileges:true" in security
                 and not host.get("PortBindings") and not host.get("Devices")
                 and host.get("PidMode", "") == "", "LIVE_ISOLATION")
            images = json.loads(self._run([
                "/usr/bin/docker", "image", "inspect", release["image_digest"]]))
            need(isinstance(images, list) and len(images) == 1
                 and images[0]["Id"] == release["image_digest"], "LIVE_IMAGE_METADATA")
            image_config = images[0]["Config"]
            entries, defaults = config.get("Env") or [], image_config.get("Env") or []
            actual_env = dict(value.split("=", 1) for value in entries)
            expected_env = dict(value.split("=", 1) for value in defaults)
            selected_env = service.get("environment") or {}
            need(len(expected_env) == len(defaults) and isinstance(selected_env, dict)
                 and all(value is not None for value in selected_env.values()),
                 "LIVE_CONFIGURATION_SCHEMA")
            expected_env.update({name: str(value) for name, value in selected_env.items()})
            need(len(actual_env) == len(entries) and actual_env == expected_env,
                 "LIVE_CONFIGURATION")
            for key, field in (("command", "Cmd"), ("entrypoint", "Entrypoint")):
                expected = service.get(key, image_config.get(field))
                need((expected is None or isinstance(expected, list))
                     and config.get(field) == expected, "LIVE_COMMAND")
        except (KeyError, TypeError, ValueError) as exc:
            raise original.ComponentReleaseDenied(
                "COMPONENT_NORMAL_LIVE_CONTAINER_SCHEMA") from exc
        return True


class NormalComponentController(original.ComponentReleaseController):
    """One-component transaction, using existing locked journal and rollback."""

    def __init__(self, *, teams_verify: Callable[..., Mapping[str, Any]],
                 **kwargs: Any) -> None:
        super().__init__(**kwargs)
        need(callable(teams_verify), "SIGNED_TEAMS_ROOT_HANDLER")
        if self.production:
            need(os.geteuid() == 0 and Path(__file__).resolve() == ROOT_MODULE
                 and not ROOT_MODULE.is_symlink(), "TRUSTED_SOURCE")
        self.teams_verify = teams_verify

    def _claim(self, m, reference, *, historical: bool):
        need(isinstance(reference, dict) and set(reference) == REFERENCE_FIELDS,
             "ORIGINAL_TEAMS_REFERENCE")
        need(type(reference["approval_id"]) is str
             and re.fullmatch(r"planapproval-(?:objective-)?[0-9a-f]{32}",
                              reference["approval_id"]) is not None
             and type(reference["step_index"]) is int
             and 0 <= reference["step_index"] < 12
             and all(original._digest(reference[k]) for k in
                     ("plan_fingerprint", "claim_id", "owner_evidence_sha256")),
             "ORIGINAL_TEAMS_REFERENCE")
        # The handler is supplied ONLY by the separately admitted, original
        # Root Teams objective and reauthorizes while the host lock is held.
        verified = self.teams_verify(m, reference, historical=historical)
        need(verified == reference, "SIGNED_TEAMS_CLAIM_CHANGED")
        return reference

    def _active(self, component_id):
        candidate = super()._active(component_id)
        if candidate is None:
            return None
        releases, _, _, active = self._paths()
        manifest = original._load_json(original.trusted_file(
            releases / candidate / "manifest.json", production=self.production))
        record = original._load_json(original.trusted_file(
            active / (component_id + ".json"), production=self.production,
            allow_owner_write=True))
        need(record == {"component_id": component_id, "candidate_sha": candidate,
                        "manifest_sha256": original.digest(original.canonical(manifest))}
             and manifest.get("component_id") == component_id
             and manifest.get("candidate_sha") == candidate, "ACTIVE_MANIFEST_CHANGED")
        return candidate

    def _freeze_bytes(self, m):
        raw = policy_bytes(production=self.production, root=self.root)
        need(sha256(raw).hexdigest() == m["release_policy_sha256"],
             "ROOT_POLICY_CHANGED")
        return raw

    def _verify_protected_snapshot(self):
        data = self.verify_protected()
        need(isinstance(data, Mapping) and set(data) == set(original.PROTECTED),
             "PROTECTED_PEERS")
        for name, state in data.items():
            stopped_shadow = name == "jason-pmv4-shadow-gateway"
            need(isinstance(state, Mapping)
                 and type(state.get("running")) is bool
                 and state.get("health") in ("healthy", "unhealthy", "none", None)
                 and all(isinstance(state.get(k), str) and state[k]
                         for k in ("id", "image", "started_at"))
                 and (stopped_shadow or
                      (state["running"] is True and state["health"] in ("healthy", "none", None)))
                 and (not stopped_shadow or state["running"] is False or
                      state["health"] in ("healthy", "none", None)),
                 "PROTECTED_HEALTH")
        return data

    @staticmethod
    def _same_protected(before, after):
        return all(all(before[name][k] == after[name][k] for k in
                       ("id", "image", "started_at", "running", "health"))
                   for name in original.PROTECTED)

    def readiness(self, m):
        """Validate existing immutable artifacts before asking for a decision."""
        manifest_valid(m)
        releases, receipts, _, _ = self._paths()
        current = self._active(m["component_id"])
        prev = None if m["rollback_sha"] == original.ZERO else m["rollback_sha"]
        need(current == prev
             and self.observe_component(m["compose_project"]) == prev,
             "ROLLBACK_NOT_CURRENT")
        bundle = self._bundle(m)
        if prev is not None:
            old = original._load_json(original.trusted_file(
                releases / prev / "manifest.json", production=self.production))
            (original.validate_manifest if old.get("schema_version") == "1.0"
             else manifest_valid)(old)
            need(old["candidate_sha"] == prev and old["component_id"] == m["component_id"],
                 "PRIOR_BUNDLE")
            previous = self._bundle(old)
            need(self.verify_component(previous, old) is True, "PRIOR_COMPONENT_READBACK")
        need(self.verify_source_and_ci(m["candidate_sha"]) is True,
             "PROTECTED_CI")
        need(self.verify_image(m["image_digest"], m["candidate_sha"]) is True,
             "IMAGE_PROVENANCE")
        protected = self._verify_protected_snapshot()
        self._freeze_bytes(m)
        used = self._check_pending(receipts)
        return bundle, protected, used

    def preflight(self, m, reference):
        bundle, protected, used = self.readiness(m)
        claim = self._claim(m, reference, historical=False)
        need(claim["approval_id"] not in used, "APPROVAL_REPLAY")
        release = original.VerifiedRelease(
            m["component_id"], m["candidate_sha"], m["rollback_sha"],
            claim["approval_id"], original.digest(original.canonical(m)),
            m["scope_sha256"])
        return release, bundle, protected

    @contextmanager
    def transaction(self):
        """Reuse the original host and component locks for observation/effects."""
        with self.host_transaction():
            _, _, control, _ = self._paths()
            lock = control / "component-release.lock"
            original.trusted_file(lock, production=self.production, max_bytes=4096,
                                  allow_owner_write=True)
            with lock.open("rb") as stream:
                try:
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as exc:
                    raise original.ComponentReleaseDenied("COMPONENT_TRANSACTION_BUSY") from exc
                yield

    def promote(self, m, teams_reference):
        """Signed Teams only; all effects occur under original shared locks."""
        with self.transaction():
            _, receipts, _, active = self._paths()
            verified, bundle, peers = self.preflight(m, teams_reference)
            previous = (None if verified.rollback_sha == original.ZERO else
                        self.root / "releases" / verified.rollback_sha)
            path = receipts / ("owner-" + verified.approval_id + ".json")
            journal = {
                "schema_version": "2.0", "state": "started",
                "authority_kind": "verified_original_teams_plan",
                "teams_claim": dict(teams_reference),
                "component_id": verified.component_id,
                "release_id": original.release_id(verified.candidate_sha),
                "approval_id": verified.approval_id,
                "candidate_sha": verified.candidate_sha,
                "rollback_sha": verified.rollback_sha,
                "manifest_sha256": verified.manifest_sha256,
                "scope_sha256": verified.scope_sha256,
                "release_policy_sha256": m["release_policy_sha256"],
                "started_at": datetime.now(timezone.utc).isoformat(),
                "protected_before": dict(peers),
            }
            original._atomic_json(path, journal)
            with self.freeze_transaction(m["release_policy_sha256"]):
                try:
                    self.activate_component(bundle, m)
                    need(self.observe_component(m["compose_project"]) ==
                         verified.candidate_sha, "ACTIVATION")
                    need(self.verify_component(bundle, m) is True, "ACCEPTANCE")
                    need(self._same_protected(peers, self._verify_protected_snapshot()),
                         "PROTECTED_CHANGED")
                except BaseException:
                    try:
                        self.restore_component(previous, m)
                        expected = None if previous is None else verified.rollback_sha
                        need(self.observe_component(m["compose_project"]) == expected
                             and self.verify_component(previous, m) is True
                             and self._same_protected(
                                 peers, self._verify_protected_snapshot()),
                             "ROLLBACK_READBACK")
                        journal["state"] = "rolled_back"
                        journal["finished_at"] = datetime.now(timezone.utc).isoformat()
                        original._replace_json(path, journal)
                    except BaseException:
                        pass  # unresolved STARTED receipt blocks future promotion
                    raise
            self._freeze_bytes(m)
            row = {"component_id": verified.component_id,
                   "candidate_sha": verified.candidate_sha,
                   "manifest_sha256": verified.manifest_sha256}
            target = active / (verified.component_id + ".json")
            if target.exists() or target.is_symlink():
                original._replace_json(target, row)
            else:
                original._atomic_json(target, row)
            journal["state"] = "accepted"
            journal["finished_at"] = datetime.now(timezone.utc).isoformat()
            original._replace_json(path, journal)
            return {"status": "component_accepted",
                    "component_id": verified.component_id,
                    "candidate_sha": verified.candidate_sha,
                    "rollback_sha": verified.rollback_sha,
                    "approval_id": verified.approval_id,
                    "protected_services_changed": False}

    def recover_interrupted_rollback(self, *, expected_manifest=None):
        """Recover only one existing claim; never create or reissue an approval."""
        with self.transaction():
            releases, receipts, _, active = self._paths()
            rows = []
            for path in receipts.iterdir():
                row = original._load_json(original.trusted_file(
                    path, production=self.production, allow_owner_write=True))
                if path.name != "owner-" + str(row.get("approval_id")) + ".json":
                    raise original.ComponentReleaseDenied("COMPONENT_RECEIPT_ID_MISMATCH")
                if row.get("state") == "started":
                    rows.append((path,row))
                else:
                    need(row.get("state") in ("accepted","rolled_back"), "RECEIPT_STATE")
            if not rows:
                return {"status":"nothing_pending","production_mutation":False}
            need(len(rows)==1, "UNRESOLVED_TRANSACTION_COUNT")
            path, journal = rows[0]
            if expected_manifest is not None:
                manifest_valid(expected_manifest)
                if journal.get("component_id") != expected_manifest["component_id"]:
                    return {"status": "other_component_pending", "production_mutation": False}
                need(journal.get("manifest_sha256") ==
                     original.digest(original.canonical(expected_manifest)),
                     "RECOVERY_EXPECTED_MANIFEST")
            need(journal.get("schema_version")=="2.0"
                 and journal.get("authority_kind")=="verified_original_teams_plan",
                 "RECOVERY_SCHEME")
            candidate = journal["candidate_sha"]
            m = original._load_json(original.trusted_file(
                releases / candidate / "manifest.json", production=self.production))
            manifest_valid(m)
            need(journal.get("candidate_sha")==m["candidate_sha"]
                 and journal.get("rollback_sha")==m["rollback_sha"]
                 and journal.get("component_id")==m["component_id"]
                 and journal.get("manifest_sha256")==original.digest(original.canonical(m))
                 and journal.get("scope_sha256")==m["scope_sha256"]
                 and journal.get("release_policy_sha256")==m["release_policy_sha256"]
                 and journal.get("release_id")==original.release_id(candidate)
                 and journal.get("approval_id")==journal["teams_claim"].get("approval_id"),
                 "RECOVERY_SCOPE")
            self._bundle(m)
            self._claim(m, journal["teams_claim"], historical=True)
            before=journal["protected_before"]
            need(self._same_protected(before,self._verify_protected_snapshot()),
                 "RECOVERY_PROTECTED")
            prev = None if m["rollback_sha"]==original.ZERO else m["rollback_sha"]
            current=self._active(m["component_id"])
            observed=self.observe_component(m["compose_project"])
            need(current in (None,prev,candidate)
                 and observed in (None,prev,candidate), "RECOVERY_BASELINE")
            self._freeze_bytes(m)
            previous = None if prev is None else releases / prev
            with self.freeze_transaction(m["release_policy_sha256"]):
                self.restore_component(previous,m)
                need(self.observe_component(m["compose_project"])==prev
                     and self.verify_component(previous,m) is True
                     and self._same_protected(before,self._verify_protected_snapshot()),
                     "RECOVERY_ROLLBACK")
            self._freeze_bytes(m)
            target = active / (m["component_id"] + ".json")
            if prev is None and target.exists():
                need(current==candidate, "RECOVERY_ACTIVE_POINTER")
                target.unlink()
            elif prev is not None and current==candidate:
                old=original._load_json(original.trusted_file(
                    previous / "manifest.json",production=self.production))
                original._replace_json(target,{
                    "component_id":m["component_id"],
                    "candidate_sha":prev,
                    "manifest_sha256":original.digest(original.canonical(old))})
            journal["state"]="rolled_back"
            journal["reconciled"]=True
            journal["finished_at"]=datetime.now(timezone.utc).isoformat()
            original._replace_json(path,journal)
            return {"status":"component_rollback_verified",
                    "candidate_sha":candidate,
                    "rollback_sha":m["rollback_sha"],
                    "protected_services_changed":False}

# This is an additional typed operation in the existing native production
# contract, selected only by independently enrolled Root configuration.
CAPABILITY = "release.production.native.promote"
VERSION = "2.0.0"
ACTION = "RELEASE-EXACT-INDEPENDENT-COMPONENT"
SCOPE_SCHEMA = "independent-component-release-v2"


def native_scope(manifest):
    """The existing component scope and full manifest are different records."""
    manifest_valid(manifest)
    scope = {key: manifest[key] for key in original.SCOPE_FIELDS}
    original.validate_scope(manifest, scope)
    return scope


def release_arguments(manifest):
    native_scope(manifest)
    return {
        **{key: manifest[key] for key in (
            "component_id", "candidate_sha", "rollback_sha", "scope_sha256",
            "release_policy_sha256")},
        "manifest_sha256": original.digest(original.canonical(manifest)),
        "action_id": ACTION, "scope_schema_id": SCOPE_SCHEMA,
    }


def profile_for(manifest, policy_digest):
    from tools.pmv4_teams_objective_admission import ReviewedNativeProfile
    args = release_arguments(manifest)
    provider = manifest["provider_scope"]
    return ReviewedNativeProfile(
        manifest["component_id"], policy_digest,
        "Deploy the exact reviewed independent component",
        "Replace only " + manifest["component_id"] +
        " using its enrolled image, mounts and configuration. Verify the result "
        "and restore the exact previous component if verification fails.",
        "No new permissions, credentials or cross-component changes. Provider: " +
        provider["provider"] + "; client: " + provider["client_id"] +
        "; scope: " + provider["scope_id"] + ".",
        ({"capability_name": CAPABILITY, "capability_version": VERSION,
          "arguments": args},), maximum_lifetime_seconds=900)


def _manifest_from_bundle(component_id, candidate_sha, *, root, production):
    need(original._slug(component_id) and original._sha(candidate_sha),
         "EXACT_BUNDLE_SELECTOR")
    need((production and root == original.PRODUCTION_ROOT) or (
        not production and root.is_absolute() and Path("/tmp") in root.resolve().parents),
        "FIXED_OR_DISPOSABLE_ROOT")
    original.trusted_dir(root, production=production)
    original.trusted_dir(root / "releases", production=production)
    bundle = root / "releases" / candidate_sha
    original.trusted_dir(bundle, production=production)
    manifest = original._load_json(original.trusted_file(
        bundle / "manifest.json", production=production))
    manifest_valid(manifest)
    need(manifest["component_id"] == component_id
         and manifest["candidate_sha"] == candidate_sha, "BUNDLE_SELECTOR_CHANGED")
    return manifest


class IndependentComponentObjective:
    """Original canonical Teams claim through the existing component primitive.

    The Root worker supplies its existing store and signature verifier. Neither
    the request nor release data can select a callback, path or executable.
    """

    def __init__(self, manifest, policy_digest, *, store, authenticator,
                 allowed_machine_identities, production=True, host=None,
                 root=original.PRODUCTION_ROOT):
        from tools.pmv4_teams_objective_store import RootObjectiveStore
        need(isinstance(store, RootObjectiveStore)
             and store.production is production, "ORIGINAL_ROOT_STORE")
        need(callable(getattr(authenticator, "authenticate", None))
             and isinstance(allowed_machine_identities, frozenset)
             and bool(allowed_machine_identities), "ORIGINAL_GATEWAY_VERIFIER")
        if production:
            need(os.geteuid() == 0 and sys.flags.isolated == 1
                 and sys.dont_write_bytecode and Path(__file__).resolve() == ROOT_MODULE
                 and host is None and root == original.PRODUCTION_ROOT,
                 "OBJECTIVE_INSTALLED_ROOT_REQUIRED")
            host = NormalComponentHost(production=True)
        else:
            need(host is not None and root.is_absolute()
                 and Path("/tmp") in root.resolve().parents, "DISPOSABLE_OBJECTIVE")
        self._manifest = deepcopy(manifest)
        self.profile = profile_for(self._manifest, policy_digest)
        self._store, self._authenticator = store, authenticator
        self._machines, self._host = allowed_machine_identities, host
        self._root, self._production = root, production
        # The host's existing protected configuration independently enrolls
        # the component and bounds every mount, credential path and network.
        host._profile(self._manifest["component_id"])

    def _reference(self, claim):
        from tools.scoped_backport_coordinated import teams_reference
        need(isinstance(claim, Mapping) and claim.get("step_index") == 0
             and {key: claim.get("step_material", {}).get(key) for key in
                  ("capability_name", "capability_version", "arguments")} ==
                 self.profile.expected_steps()[0], "EXACT_NATIVE_STEP")
        return teams_reference(claim, capability=CAPABILITY, version=VERSION,
                               arguments=release_arguments(self._manifest))

    def _historical(self, reference):
        from tools.scoped_backport_coordinated import retained_teams_claim
        # The canonical completion path already holds the plan lock. Reuse
        # its immutable-record verifier without taking that same lock again.
        # These original records never change after native claim admission.
        directory = self._store._plan(reference["approval_id"])
        read = lambda name: self._store._read(directory / name)
        claim = read("claim-" + str(reference["step_index"]) + ".json")
        need(self._reference(claim) == reference, "ORIGINAL_CLAIM_CHANGED")
        retained_teams_claim(reference, read_record=read, capability=CAPABILITY,
                             version=VERSION,
                             arguments=release_arguments(self._manifest))
        decision = read("verified-decision.json")
        try:
            machine = self._authenticator.authenticate(decision["signed_envelope"])
        except Exception as exc:
            raise original.ComponentReleaseDenied(
                "COMPONENT_NORMAL_ORIGINAL_GATEWAY_SIGNATURE") from exc
        need(machine in self._machines, "ORIGINAL_GATEWAY_NOT_REGISTERED")
        return claim

    def _controller(self, *, reauthorize=None):
        def verify(manifest, reference, *, historical):
            need(manifest == self._manifest, "NATIVE_MANIFEST_CHANGED")
            self._historical(reference)
            if not historical:
                need(callable(reauthorize), "LIVE_ROOT_REAUTHORIZATION_REQUIRED")
                current = reauthorize()
                need(self._reference(current) == reference
                     and current.get("already_verified") is False,
                     "LIVE_ROOT_CLAIM_CHANGED")
            return reference
        host = self._host
        return NormalComponentController(
            root=self._root, host_transaction=host.host_transaction,
            freeze_transaction=host.freeze_transaction, verify_protected=host.protected,
            verify_source_and_ci=host.source_and_ci, verify_image=host.image,
            observe_component=host.observe, activate_component=host.activate,
            restore_component=host.restore, verify_component=host.verify_component,
            production=self._production, teams_verify=verify)

    def preflight(self, *, step_index, after_attempt):
        need(type(step_index) is int and step_index == 0
             and type(after_attempt) is bool, "OBJECTIVE_STEP")
        controller = self._controller()
        # Review is observation, not admission. The existing promote method
        # repeats full readiness under both native locks before claiming an
        # effect. Root reauthorization also calls this read-only port while
        # those locks are already held; acquiring them again would deadlock.
        if after_attempt:
            controller._bundle(self._manifest)
            controller._freeze_bytes(self._manifest)
        else:
            controller.readiness(self._manifest)
        return True

    def prove_unattempted(self, claim):
        reference = self._reference(claim)
        controller = self._controller()
        with controller.transaction():
            self._historical(reference)
            _, receipts, _, _ = controller._paths()
            # Any durable intent, including a terminal journal, forbids a
            # second mutation. Observation never creates/consumes authority.
            path = receipts / ("owner-" + reference["approval_id"] + ".json")
            if os.path.lexists(path):
                return False
            controller._bundle(self._manifest)
            controller._check_pending(receipts)
            previous = (None if self._manifest["rollback_sha"] == original.ZERO
                        else self._manifest["rollback_sha"])
            need(controller._active(self._manifest["component_id"]) == previous
                 and controller.observe_component(self._manifest["compose_project"]) == previous,
                 "NO_EFFECT_ORIGINAL_CHANGED")
            return True

    def execute(self, claim, *, reauthorize):
        reference = self._reference(claim)
        # The controller persists its exact consumed intent before Compose.
        # Its verifier calls reauthorize only while both native locks are held.
        return self._controller(reauthorize=reauthorize).promote(
            self._manifest, reference)

    def _journal(self, controller, reference):
        _, receipts, _, _ = controller._paths()
        journal = original._load_json(original.trusted_file(
            receipts / ("owner-" + reference["approval_id"] + ".json"),
            production=self._production, allow_owner_write=True))
        manifest = self._manifest
        need(journal.get("schema_version") == "2.0"
             and journal.get("authority_kind") == "verified_original_teams_plan"
             and journal.get("teams_claim") == reference
             and journal.get("approval_id") == reference["approval_id"]
             and journal.get("release_id") == original.release_id(manifest["candidate_sha"])
             and all(journal.get(key) == manifest[key] for key in (
                 "component_id", "candidate_sha", "rollback_sha", "scope_sha256",
                 "release_policy_sha256"))
             and journal.get("manifest_sha256") ==
                 original.digest(original.canonical(manifest)), "NATIVE_JOURNAL_SCOPE")
        return journal

    def readback(self, claim):
        reference = self._reference(claim)
        controller = self._controller()
        common = {
            **{key: reference[key] for key in
               ("approval_id", "plan_fingerprint", "step_index", "claim_id")},
            **{key: release_arguments(self._manifest)[key] for key in
               ("candidate_sha", "scope_sha256", "manifest_sha256")}}
        with controller.transaction():
            self._historical(reference)
            journal = self._journal(controller, reference)
            state = journal.get("state")
            need(state in ("accepted", "rolled_back"), "NATIVE_RESULT_NOT_TERMINAL")
            controller._bundle(self._manifest)
            expected = self._manifest["candidate_sha"] if state == "accepted" else (
                None if self._manifest["rollback_sha"] == original.ZERO
                else self._manifest["rollback_sha"])
            bundle = None if expected is None else self._root / "releases" / expected
            if bundle is not None:
                retained = original._load_json(original.trusted_file(
                    bundle / "manifest.json", production=self._production))
                (original.validate_manifest if retained.get("schema_version") == "1.0"
                 else manifest_valid)(retained)
                need(retained["component_id"] == self._manifest["component_id"]
                     and retained["candidate_sha"] == expected, "NATIVE_RETAINED_BUNDLE")
                controller._bundle(retained)
            need(controller._active(self._manifest["component_id"]) == expected
                 and controller.observe_component(self._manifest["compose_project"]) == expected
                 and controller.verify_component(bundle, self._manifest) is True
                 and controller._same_protected(journal["protected_before"],
                                                 controller._verify_protected_snapshot()),
                 "NATIVE_RESULT_READBACK")
            controller._freeze_bytes(self._manifest)
            if state == "rolled_back":
                return {"status": "verified_rolled_back", **common,
                        "native_result_sha256": original.digest(original.canonical(journal)),
                        "verified_at": datetime.now(timezone.utc).isoformat()}
        return {"status": "verified", **common}

    def recover_interrupted(self):
        # Historical verification authorizes only completion/rollback of an
        # existing consumed transaction, never a fresh deployment.
        return self._controller().recover_interrupted_rollback(
            expected_manifest=self._manifest)


def prepare_reviewed_scope(*, component_id, candidate_sha, reviewed_sha,
                           rollback_sha, policy_digest, store, authenticator,
                           allowed_machine_identities, production=True, host=None,
                           root=original.PRODUCTION_ROOT):
    need(candidate_sha == reviewed_sha, "EXACT_ATTESTED_SOURCE")
    manifest = _manifest_from_bundle(component_id, candidate_sha,
                                    root=root, production=production)
    need(manifest["rollback_sha"] == rollback_sha, "EXACT_REVIEWED_ROLLBACK")
    action = IndependentComponentObjective(
        manifest, policy_digest, store=store, authenticator=authenticator,
        allowed_machine_identities=allowed_machine_identities,
        production=production, host=host, root=root)
    action.preflight(step_index=0, after_attempt=False)
    return native_scope(manifest), action.profile


def load_reviewed_offer(offer, policy_digest, *, store, authenticator,
                        allowed_machine_identities, production=True, host=None,
                        root=original.PRODUCTION_ROOT):
    need(isinstance(offer, dict) and set(offer) ==
         {"component_id", "profile_sha256", "scope", "profile"}, "RETAINED_OFFER")
    scope = offer["scope"]
    need(isinstance(scope, dict) and set(scope) == original.SCOPE_FIELDS,
         "RETAINED_NATIVE_SCOPE")
    manifest = _manifest_from_bundle(offer["component_id"], scope["candidate_sha"],
                                    root=root, production=production)
    action = IndependentComponentObjective(
        manifest, policy_digest, store=store, authenticator=authenticator,
        allowed_machine_identities=allowed_machine_identities,
        production=production, host=host, root=root)
    need(scope == native_scope(manifest)
         and offer["profile"] == action.profile.material()
         and offer["profile_sha256"] == action.profile.sha256,
         "RETAINED_OFFER_CHANGED")
    return action
