#!/usr/bin/env python3
"""Retired-freeze, signed-Teams adaptation of the installed independent component.

Uses the original Root-pinned component controller's validation and transaction
primitives. This source is inert until separately pinned to Root and admitted
through the existing original signed-Teams native action. It never signs a vote.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import fcntl
import json
import os
from pathlib import Path
import re
from typing import Any, Callable, Mapping

from tools import independent_component_release as original
from tools.independent_component_host_adapter import IndependentComponentHost

ROOT_MODULE = Path(
    "/opt/jason/independent-component-release/trusted/tools/"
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

    def _bundle(self, m):
        releases, _, _, _ = self._paths()
        bundle = releases / m["candidate_sha"]
        original.trusted_dir(bundle, production=self.production)
        need(original._load_json(original.trusted_file(
             bundle / "manifest.json", production=self.production)) == m,
             "BUNDLE_MANIFEST")
        scope = original._load_json(original.trusted_file(
            bundle / "scope.json", production=self.production))
        original.validate_scope(m, scope)
        for filename, digest in (("compose.yaml", m["compose_sha256"]),
                                 ("config.json", m["config_sha256"])):
            raw = original.trusted_file(
                bundle / filename, production=self.production, max_bytes=131072)
            need(sha256(raw).hexdigest() == digest, "BUNDLE_DIGEST")
            if filename == "compose.yaml":
                original.validate_compose(raw, m)
        boundary = original.trusted_file(
            bundle / "boundary.sqlite3", production=self.production)
        need(sha256(boundary).hexdigest() == m["boundary_sha256"],
             "BOUNDARY_DIGEST")
        original.validate_boundary_snapshot(bundle / "boundary.sqlite3", m)
        return bundle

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

    def preflight(self, m, reference):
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
            need(old["candidate_sha"] == prev and old["component_id"] == m["component_id"],
                 "PRIOR_BUNDLE")
        need(self.verify_source_and_ci(m["candidate_sha"]) is True,
             "PROTECTED_CI")
        need(self.verify_image(m["image_digest"], m["candidate_sha"]) is True,
             "IMAGE_PROVENANCE")
        protected = self._verify_protected_snapshot()
        self._freeze_bytes(m)
        used = self._check_pending(receipts)
        claim = self._claim(m, reference, historical=False)
        need(claim["approval_id"] not in used, "APPROVAL_REPLAY")
        release = original.VerifiedRelease(
            m["component_id"], m["candidate_sha"], m["rollback_sha"],
            claim["approval_id"], original.digest(original.canonical(m)),
            m["scope_sha256"])
        return release, bundle, protected

    def promote(self, m, teams_reference):
        """Signed Teams only; all effects occur under original shared locks."""
        with self.host_transaction():
            _, receipts, control, active = self._paths()
            lock = control / "component-release.lock"
            original.trusted_file(lock, production=self.production, max_bytes=4096,
                                  allow_owner_write=True)
            with lock.open("rb") as stream:
                try:
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as exc:
                    raise original.ComponentReleaseDenied("COMPONENT_TRANSACTION_BUSY") from exc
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

    def recover_interrupted_rollback(self):
        """Recover only one existing claim; never create or reissue an approval."""
        with self.host_transaction():
            releases, receipts, control, active = self._paths()
            lock = control / "component-release.lock"
            original.trusted_file(lock, production=self.production, max_bytes=4096,
                                  allow_owner_write=True)
            with lock.open("rb") as stream:
                try:
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as exc:
                    raise original.ComponentReleaseDenied("COMPONENT_TRANSACTION_BUSY") from exc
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
