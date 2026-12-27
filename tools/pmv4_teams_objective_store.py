"""Protected enrollment and one-use native claims for the existing plan service.

The canonical human decision stays in the existing ApprovalRequestService.
This store retains Root's independently verified original evidence and native
claim/readback facts. It never votes, signs an Owner credential or runs commands.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
from hashlib import sha256
import fcntl
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile
from typing import Any, Callable, Mapping

from tools.pmv4_teams_objective_admission import (
    TeamsObjectiveDenied, canonical, need, plan_digest, timestamp, validate_enrollment,
    verify_original_teams_decision,
)

def _atomic_json(path, record):
    """Publish a private immutable receipt under the Root plan lock.

    Staging owns a newly created private directory. Every subsequent writer
    holds its plan lock; operator-writable ancestors are never used here.
    """
    if os.path.lexists(path):
        raise FileExistsError("immutable Root receipt already exists")
    fd, temporary = tempfile.mkstemp(prefix=".objective-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(canonical(record)); stream.flush(); os.fsync(stream.fileno())
        os.rename(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try: os.fsync(directory)
        finally: os.close(directory)
    finally:
        if os.path.lexists(temporary):
            os.unlink(temporary)


ROOT = Path("/var/lib/jason-owner-release/objectives")
ENTRY = Path("/usr/local/lib/jason/owner-objective/trusted/tools/pmv4_teams_objective_store.py")
ANCHOR_ENTRY = Path("/usr/local/lib/jason/owner-objective/anchor/tools/pmv4_teams_objective_store.py")


def require_installed_store(root):
    entry=Path(__file__).resolve()
    generation=re.fullmatch(r"/usr/local/lib/jason/owner-objective/anchor-generations/[0-9a-f]{40}-[0-9a-f]{24}/tools/pmv4_teams_objective_store.py",str(entry))
    need(os.geteuid()==0 and root==ROOT and (entry in (ENTRY,ANCHOR_ENTRY) or generation is not None),
         "INSTALLED_ROOT_STORE_REQUIRED")
    if entry!=ENTRY:
        # The independent copy must pass its complete separately enrolled
        # root-owned closure verification. A second path alone is not trust.
        from tools.owner_objective_maintenance_anchor import verify_anchor
        _,p=verify_anchor()
        need(entry==p.ANCHOR/"tools/pmv4_teams_objective_store.py","VERIFIED_GENERATION_STORE_REQUIRED")
_ID = re.compile(r"planapproval-(?:objective-)?[0-9a-f]{32}\Z")


class RootObjectiveStore:
    def __init__(self, *, root: Path = ROOT, production: bool = True):
        if production:
            require_installed_store(root)
        else:
            need(root.is_absolute() and Path("/tmp") in root.resolve().parents,
                 "DISPOSABLE_STORE_REQUIRED")
        self.root, self.production = root, production
        self._directory(root)

    def _directory(self, path: Path) -> None:
        m = path.lstat()
        need(not path.is_symlink() and path.resolve() == path and stat.S_ISDIR(m.st_mode)
             and m.st_uid == os.geteuid() and stat.S_IMODE(m.st_mode) == 0o700,
             "ROOT_DIRECTORY_IDENTITY")

    def _plan(self, approval_id: str) -> Path:
        need(type(approval_id) is str and _ID.fullmatch(approval_id) is not None,
             "ROOT_PLAN_ID")
        path = self.root / approval_id
        self._directory(path)
        return path

    def _read(self, path: Path) -> dict:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            m = os.fstat(stream.fileno())
            link = path.lstat()
            need(stat.S_ISREG(m.st_mode) and not stat.S_ISLNK(link.st_mode)
                 and (m.st_dev, m.st_ino) == (link.st_dev, link.st_ino)
                 and m.st_uid == os.geteuid() and m.st_nlink == 1
                 and stat.S_IMODE(m.st_mode) == 0o600 and 0 < m.st_size <= 196608,
                 "ROOT_FILE_IDENTITY")
            raw = stream.read(196609)
        need(len(raw) == m.st_size, "ROOT_FILE_CHANGED")
        data = json.loads(raw)
        need(isinstance(data, dict), "ROOT_FILE_SCHEMA")
        return data

    @contextmanager
    def _locked(self, path: Path, *, nonblocking: bool = False):
        fd = os.open(path / "root-plan.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        acquired = False
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0))
            except BlockingIOError:
                raise TeamsObjectiveDenied("TEAMS_OBJECTIVE_ROOT_PLAN_BUSY") from None
            acquired = True
            m = os.fstat(fd)
            need(stat.S_ISREG(m.st_mode) and m.st_nlink == 1
                 and m.st_uid == os.geteuid() and stat.S_IMODE(m.st_mode) == 0o600,
                 "ROOT_LOCK_IDENTITY")
            yield
        finally:
            if acquired:
                fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def reviewed_offer(self, component_id):
        """Read the active exact reviewed profile from existing Root custody."""
        need(isinstance(component_id, str) and re.fullmatch(
            r"[a-z][a-z0-9-]{0,79}", component_id) is not None, "REVIEW_COMPONENT")
        pointer = self.root / ("review-" + component_id + ".json")
        if not os.path.lexists(pointer):
            return None
        ref = self._read(pointer)
        need(set(ref) == {"component_id", "profile_sha256"}
             and ref["component_id"] == component_id
             and re.fullmatch(r"[0-9a-f]{64}", ref["profile_sha256"]) is not None,
             "REVIEW_POINTER")
        row = self._read(self.root / ("review-" + component_id + "-"
                                     + ref["profile_sha256"] + ".json"))
        need(set(row) == {"component_id", "profile_sha256", "scope", "profile"}
             and all(row[k] == ref[k] for k in ref)
             and plan_digest(row["profile"]) == ref["profile_sha256"], "REVIEW_MATERIAL")
        return row

    def require_review_replaceable(self, prior, *, at):
        """Retire a review only after its cards and native claims are resolved."""
        if prior is None:
            return
        for path in self.root.iterdir():
            if not _ID.fullmatch(path.name):
                continue
            self._directory(path)
            enrollment = self._read(path / "enrollment.json")
            steps = enrollment["material"]["requests"]
            if not any(step["arguments"].get("native_profile_sha256") ==
                       prior["profile_sha256"] for step in steps):
                continue
            status = self.status(approval_id=path.name)
            if status["state"] in ("verified_complete", "verified_not_started", "verified_rolled_back"):
                continue
            # A retained claim without independent completion is never
            # made obsolete merely by expiry or replacement of an offer.
            need(not any(path.glob("claim-*.json")), "REVIEW_UNRESOLVED_NATIVE_CLAIM")
            need((path / "revoked.json").exists() or
                 at >= timestamp(enrollment["material"]["scope"]["expires_at"]),
                 "REVIEW_ACTIVE_APPROVAL")

    def retain_reviewed_offer(self, *, scope, profile, at):
        """Retain a typed review, not an approval or a grant.

        Called only by the installed worker under its existing serialization
        lock. Never supersede a live card or an unresolved native claim.
        """
        from tools.pmv4_teams_objective_admission import ReviewedNativeProfile
        from tools.scoped_backport_release import digest
        need(isinstance(profile, ReviewedNativeProfile) and isinstance(scope, dict),
             "REVIEW_TYPED_PROFILE")
        component = profile.component_id
        material = profile.material()
        need(all(step["arguments"].get("component_id") == component
                 and step["arguments"].get("scope_sha256") == digest(scope)
                 for step in material["steps"]), "REVIEW_EXACT_SCOPE")
        row = dict(component_id=component, profile_sha256=profile.sha256,
                   scope=scope, profile=material)
        prior = self.reviewed_offer(component)
        if prior == row:
            return row
        self.require_review_replaceable(prior, at=at)
        path = self.root / ("review-" + component + "-" + profile.sha256 + ".json")
        if os.path.lexists(path):
            need(self._read(path) == row, "REVIEW_HISTORICAL_SCOPE_CHANGED")
        else:
            _atomic_json(path, row)
        pointer = self.root / ("review-" + component + ".json")
        ref = {key: row[key] for key in ("component_id", "profile_sha256")}
        if prior is None:
            _atomic_json(pointer, ref)
        else:
            # The pointer and immutable history share the existing Root store.
            # Under the worker lock, replace only the verified previous pointer.
            need(self.reviewed_offer(component) == prior, "REVIEW_POINTER_CHANGED")
            fd, temp = tempfile.mkstemp(prefix=".review-", dir=self.root)
            try:
                with os.fdopen(fd, "wb") as stream:
                    os.fchmod(stream.fileno(), 0o600)
                    stream.write(canonical(ref))
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temp, pointer)
                directory = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
            finally:
                if os.path.lexists(temp):
                    os.unlink(temp)
        need(self.reviewed_offer(component) == row, "REVIEW_READBACK")
        return row

    def stage(self, *, approval_id: str, material: dict, at: datetime,
              policy_digest: str, allowed_components: frozenset[str],
              allowed_requesters: frozenset[str], native_preflight: Callable[[dict], bool],
              registered_profiles=None) -> dict:
        """Preflight and retain exact candidate facts BEFORE presenting a card."""
        need(type(approval_id) is str and _ID.fullmatch(approval_id) is not None,
             "ROOT_PLAN_ID")
        candidate = dict(
            schema_version="1.0", approval_id=approval_id,
            plan_fingerprint=plan_digest(material), material=material,
            card_instance_challenge=secrets.token_hex(24), provider_message_id=None,
            staged_at=at.isoformat())
        scope, steps = validate_enrollment(candidate, policy_digest=policy_digest,
            allowed_components=allowed_components, delivery_required=False,
            registered_profiles=registered_profiles)
        need(all(s["principal_id"] in allowed_requesters for s in steps),
             "REQUESTER_NOT_REGISTERED")
        need(timestamp(candidate["staged_at"]) < timestamp(scope["expires_at"]),
             "STAGING_EXPIRED")
        # Installed code supplies this port. It must read the real immutable
        # component bundles, protected CI/health, baseline and rollback itself.
        need(callable(native_preflight) and native_preflight(candidate) is True,
             "NATIVE_PREFLIGHT")
        path = self.root / approval_id
        if path.exists() or path.is_symlink():
            self._directory(path)
            prior = self._read(path / "enrollment.json")
            need(prior["material"] == material and prior["plan_fingerprint"] == candidate["plan_fingerprint"],
                 "STAGED_PLAN_CHANGED")
            return prior
        path.mkdir(mode=0o700)
        _atomic_json(path / "enrollment.json", candidate)
        return candidate

    def record_delivery(self, *, approval_id: str, provider_message_id: str,
                        policy_digest: str, allowed_components: frozenset[str],
                        registered_profiles=None) -> None:
        path = self._plan(approval_id)
        with self._locked(path):
            enrollment = self._read(path / "enrollment.json")
            enrollment["provider_message_id"] = provider_message_id
            validate_enrollment(enrollment, policy_digest=policy_digest,
                                allowed_components=allowed_components,
                                registered_profiles=registered_profiles)
            delivery = path / "delivery.json"
            facts = {"provider_message_id": provider_message_id,
                     "plan_fingerprint": enrollment["plan_fingerprint"]}
            if delivery.exists():
                need(self._read(delivery) == facts, "DELIVERY_CHANGED_OR_REPLAYED")
                return
            _atomic_json(delivery, facts)

    def deliver(self, *, approval_id, at, policy_digest, allowed_components, native_delivery,
                registered_profiles=None):
        """Root sends its own exact review. A caller cannot attest a delivery."""
        path = self._plan(approval_id)
        with self._locked(path):
            enrollment = self._read(path / "enrollment.json")
            validate_enrollment(enrollment, policy_digest=policy_digest,
                allowed_components=allowed_components, delivery_required=False,
                registered_profiles=registered_profiles)
            need(at < timestamp(enrollment["material"]["scope"]["expires_at"]), "DELIVERY_PLAN_EXPIRED")
            delivery = path / "delivery.json"
            if delivery.exists():
                return self._read(delivery)["provider_message_id"]
            claim = path / "delivery-claim.json"
            need(not os.path.lexists(claim), "CARD_SEND_OUTCOME_UNKNOWN_NO_RESEND")
            _atomic_json(claim, {"plan_fingerprint": enrollment["plan_fingerprint"],
                                  "claimed_at": at.isoformat()})
            message = native_delivery(enrollment)
            bound = dict(enrollment, provider_message_id=message)
            validate_enrollment(bound, policy_digest=policy_digest,
                                allowed_components=allowed_components,
                                registered_profiles=registered_profiles)
            _atomic_json(delivery, {"provider_message_id": message,
                                   "plan_fingerprint": enrollment["plan_fingerprint"]})
            return message

    def _enrollment(self, path: Path) -> dict:
        enrollment = self._read(path / "enrollment.json")
        delivered = self._read(path / "delivery.json")
        need(delivered["plan_fingerprint"] == enrollment["plan_fingerprint"], "DELIVERY_SCOPE")
        enrollment["provider_message_id"] = delivered["provider_message_id"]
        return enrollment

    def _decision(self, path: Path, *, signed_envelope: Mapping[str, Any], at: datetime,
                  verify_ports: dict):
        need(not os.path.lexists(path / "revoked.json"), "ROOT_PLAN_REVOKED")
        original = path / "verified-decision.json"
        retained = self._read(original) if original.exists() else None
        if retained is not None:
            need(retained["signed_envelope"] == signed_envelope, "ORIGINAL_DECISION_CHANGED")
        verified = verify_original_teams_decision(
            enrollment=self._enrollment(path), signed_envelope=signed_envelope, at=at,
            previously_verified_at=(timestamp(retained["verified_at"]) if retained else None),
            **verify_ports)
        if retained is None:
            _atomic_json(original, {
                "signed_envelope": dict(signed_envelope), "verified_at": at.isoformat(),
                "evidence_sha256": verified.evidence_sha256,
                "plan_fingerprint": verified.plan_fingerprint,
            })
        else:
            need(retained["evidence_sha256"] == verified.evidence_sha256
                 and retained["plan_fingerprint"] == verified.plan_fingerprint,
                 "RETAINED_DECISION_CHANGED")
        return verified

    def admit(self, *, approval_id, signed_envelope, at, verify_ports):
        """Retain the real human decision while its transport is fresh.

        Native release gates remain independent. Their temporary failure must
        not discard an already verified Owner decision or demand another vote.
        """
        path = self._plan(approval_id)
        with self._locked(path):
            verified = self._decision(path, signed_envelope=signed_envelope, at=at,
                                      verify_ports=verify_ports)
            return {"approval_id": approval_id, "plan_fingerprint": verified.plan_fingerprint,
                    "owner_decision_recorded": True}

    def claim(self, *, approval_id: str, step_index: int, signed_envelope: Mapping[str, Any],
              at: datetime, verify_ports: dict, native_preflight: Callable[[dict, dict], bool],
              readback_only: bool = False) -> dict:
        path = self._plan(approval_id)
        with self._locked(path):
            enrollment = self._enrollment(path)
            steps = enrollment["material"]["requests"]
            need(type(step_index) is int and 0 <= step_index < len(steps), "STEP_INDEX")
            need(not any(path.glob("not-started-*.json")) and not any(path.glob("rolled-back-*.json")), "NATIVE_PLAN_TERMINAL_NO_EFFECT")
            # No claim or verified-decision record is written if native gates fail.
            need(callable(native_preflight) and native_preflight(enrollment, steps[step_index]) is True,
                 "NATIVE_PREFLIGHT")
            decision = self._decision(path, signed_envelope=signed_envelope,
                                      at=at, verify_ports=verify_ports)
            for prior in range(step_index):
                claimed = self._read(path / ("claim-" + str(prior) + ".json"))
                outcome = self._read(path / ("outcome-" + str(prior) + ".json"))
                need(outcome["status"] == "verified" and outcome["claim_id"] == claimed["claim_id"]
                     and outcome["plan_fingerprint"] == decision.plan_fingerprint
                     and outcome["step_index"] == prior, "PRIOR_NATIVE_STEP_NOT_VERIFIED")
            step = steps[step_index]
            claim_id = decision.claim_id(step_index, step)
            claim = dict(approval_id=approval_id, plan_fingerprint=decision.plan_fingerprint,
                         step_index=step_index, claim_id=claim_id,
                         step_material=step, owner_evidence_sha256=decision.evidence_sha256)
            target = path / ("claim-" + str(step_index) + ".json")
            if target.exists():
                need(self._read(target) == claim, "CLAIM_CHANGED")
                outcome = path / ("outcome-" + str(step_index) + ".json")
                need(outcome.exists() or readback_only,
                     "INDETERMINATE_NATIVE_CLAIM_REQUIRES_READBACK")
                return dict(claim, already_verified=outcome.exists(), readback_only=True)
            need(not readback_only, "NO_EXISTING_NATIVE_CLAIM_TO_READBACK")
            _atomic_json(target, claim)
            return dict(claim, already_verified=False)

    def reserve_dnsfilter_identity_creation(
        self, *, approval_id: str, step_index: int, signed_envelope: Mapping[str, Any],
        at: datetime, verify_ports: dict, native_preflight: Callable[[dict], bool],
    ) -> dict:
        """Durably reserve one DNSFilter creation against the original Root claim.

        Only the installed, independently admitted native handler may call this
        while holding the host transaction locks. This does not perform an effect,
        attest a host, or provide a recovery receipt. A surviving reservation
        always denies another creation, including when its outcome is unknown.
        """
        path = self._plan(approval_id)
        need(type(step_index) is int and 0 <= step_index < 12, "STEP_INDEX")
        with self._locked(path):
            target = path / ("dnsfilter-create-intent-" + str(step_index) + ".json")
            need(not os.path.lexists(target), "DNSFILTER_CREATION_ALREADY_RESERVED")
            need(not any(path.glob("not-started-*.json"))
                 and not any(path.glob("rolled-back-*.json"))
                 and not os.path.lexists(path / ("outcome-" + str(step_index) + ".json")),
                 "DNSFILTER_CLAIM_TERMINAL")
            claim = self._read(path / ("claim-" + str(step_index) + ".json"))
            need(os.path.lexists(path / "verified-decision.json"), "DNSFILTER_ORIGINAL_DECISION_REQUIRED")
            decision = self._decision(path, signed_envelope=signed_envelope,
                                      at=at, verify_ports=verify_ports)
            step = claim.get("step_material")
            need(isinstance(step, dict) and isinstance(step.get("arguments"), dict),
                 "DNSFILTER_CLAIM_MATERIAL")
            args = step["arguments"]
            requests = self._enrollment(path)["material"]["requests"]
            need(step_index < len(requests) and requests[step_index] == step
                 and decision.approval_id == approval_id
                 and claim.get("approval_id") == approval_id and claim.get("step_index") == step_index
                 and claim.get("plan_fingerprint") == decision.plan_fingerprint
                 and claim.get("owner_evidence_sha256") == decision.evidence_sha256
                 and claim.get("claim_id") == decision.claim_id(step_index, step)
                 and step.get("capability_name") == "identity.dnsfilter.recover"
                 and step.get("capability_version") == "1.0.0"
                 and args.get("action_id") == "RECOVER-EXACT-DNSFILTER-IDENTITY"
                 and args.get("scope_schema_id") == "dnsfilter-identity-recovery-v1"
                 and all(isinstance(args.get(key), str)
                         and re.fullmatch(r"[0-9a-f]{40}", args[key]) is not None
                         for key in ("candidate_sha", "rollback_sha"))
                 and args["candidate_sha"] != args["rollback_sha"]
                 and isinstance(args.get("native_profile_sha256"), str)
                 and re.fullmatch(r"[0-9a-f]{64}", args["native_profile_sha256"]) is not None
                 and isinstance(args.get("native_verifier_sha256"), str)
                 and re.fullmatch(r"[0-9a-f]{64}", args["native_verifier_sha256"]) is not None
                 and isinstance(args.get("source_evidence_sha256"), str)
                 and re.fullmatch(r"[0-9a-f]{64}", args["source_evidence_sha256"]) is not None
                 and isinstance(args.get("scope_sha256"), str)
                 and re.fullmatch(r"[0-9a-f]{64}", args["scope_sha256"]) is not None
                 and isinstance(args.get("manifest_sha256"), str)
                 and re.fullmatch(r"[0-9a-f]{64}", args["manifest_sha256"]) is not None,
                 "DNSFILTER_EXACT_CLAIM_REQUIRED")
            need(callable(native_preflight) and native_preflight(claim) is True,
                 "DNSFILTER_NATIVE_PREFLIGHT")
            # The caller must already hold the existing host transaction lock.
            # This fixed reader, not the preflight callback, supplies the
            # source facts bound into the original signed action.
            from tools.provider_secret_lifecycle import _dnsfilter_source_evidence
            measured_digest, _ = _dnsfilter_source_evidence(args)
            need(hmac.compare_digest(measured_digest, args["source_evidence_sha256"]),
                 "DNSFILTER_SOURCE_EVIDENCE_CHANGED")
            intent = {"schema_version": "1.0", "approval_id": approval_id,
                      "step_index": step_index, "claim_id": claim["claim_id"],
                      "plan_fingerprint": claim["plan_fingerprint"],
                      "owner_evidence_sha256": claim["owner_evidence_sha256"],
                      "capability_name": step["capability_name"],
                      "capability_version": step["capability_version"],
                      "action_id": args["action_id"], "scope_schema_id": args["scope_schema_id"],
                      "candidate_sha": args["candidate_sha"], "rollback_sha": args["rollback_sha"],
                      "native_profile_sha256": args["native_profile_sha256"],
                      "native_verifier_sha256": args["native_verifier_sha256"],
                      "scope_sha256": args["scope_sha256"],
                      "manifest_sha256": args["manifest_sha256"],
                      "status": "creation_reserved_outcome_unknown"}
            _atomic_json(target, intent)
            return intent

    @staticmethod
    def _validate_outcome(claim, outcome):
        args = claim["step_material"]["arguments"]
        need(outcome.get("status") == "verified"
             and outcome.get("approval_id") == claim["approval_id"]
             and outcome.get("plan_fingerprint") == claim["plan_fingerprint"]
             and outcome.get("step_index") == claim["step_index"]
             and outcome.get("claim_id") == claim["claim_id"]
             and outcome.get("candidate_sha") == args["candidate_sha"]
             and outcome.get("scope_sha256") == args["scope_sha256"]
             and outcome.get("manifest_sha256") == args["manifest_sha256"],
             "NATIVE_OUTCOME_NOT_VERIFIED")
        return outcome

    def historical_native_claim(self, *, approval_id, step_index, signed_envelope,
                                authenticator, allowed_machine_identities):
        """Read existing Root evidence only. Never grant or create a claim.

        A consumed native action may finish after the plan's deadline (or its
        Runtime may restart before retaining the verified receipt). Historical
        evidence is not current execution authority. No new step can use it.
        """
        path = self._plan(approval_id)
        with self._locked(path):
            return self._historical_native_claim_locked(
                path, approval_id=approval_id, step_index=step_index, signed_envelope=signed_envelope,
                authenticator=authenticator, allowed_machine_identities=allowed_machine_identities)

    def _historical_native_claim_locked(self, path, *, approval_id, step_index, signed_envelope,
                                        authenticator, allowed_machine_identities):
        """Verify retained original evidence while the caller holds the plan lock."""
        from tools import scoped_backport_coordinated as co
        need(type(step_index) is int and 0 <= step_index < 12, "STEP_INDEX")
        claim = self._read(path / ("claim-" + str(step_index) + ".json"))
        step = claim["step_material"]
        args = {k:v for k,v in step["arguments"].items() if k != "native_profile_sha256"}
        reference = co.teams_reference(claim, capability=step["capability_name"],
                                       arguments=args, version=step["capability_version"])
        need(reference["approval_id"] == approval_id and reference["step_index"] == step_index,
             "HISTORICAL_CLAIM_SCOPE")
        co.retained_teams_claim(reference, read_record=lambda name:self._read(path/name),
            capability=step["capability_name"], arguments=args, version=step["capability_version"])
        decision = self._read(path/"verified-decision.json")
        need(decision["signed_envelope"] == signed_envelope, "ORIGINAL_DECISION_CHANGED")
        try: machine = authenticator.authenticate(signed_envelope)
        except Exception as exc: raise TeamsObjectiveDenied("HISTORICAL_GATEWAY_SIGNATURE") from exc
        need(machine in allowed_machine_identities, "HISTORICAL_GATEWAY_NOT_REGISTERED")
        target = path / ("outcome-" + str(step_index) + ".json")
        no_effect = path / ("not-started-" + str(step_index) + ".json")
        rolled_back = path / ("rolled-back-" + str(step_index) + ".json")
        need(sum(os.path.lexists(p) for p in (target,no_effect,rolled_back)) <= 1,
             "NATIVE_CONFLICTING_TERMINAL_RECEIPTS")
        if os.path.lexists(rolled_back):
            outcome = self._validate_rolled_back(claim,self._read(rolled_back),decision)
        elif os.path.lexists(no_effect):
            outcome = self._validate_not_started(claim, self._read(no_effect),
                self._enrollment(path), decision)
        else:
            outcome = self._validate_outcome(claim,self._read(target)) if os.path.lexists(target) else None
        return claim, outcome

    def inspect_dnsfilter_mount_receipt(self, *, approval_id, step_index, signed_envelope,
                                        authenticator, allowed_machine_identities):
        """Reverify a nonterminal Root receipt; never complete or authorize a step.

        The fixed native reader executes under the plan lock and must use the existing
        nonblocking host lock without re-entering the plan store.
        """
        path = self._plan(approval_id)
        with self._locked(path):
            claim, outcome = self._historical_native_claim_locked(
                path, approval_id=approval_id, step_index=step_index, signed_envelope=signed_envelope,
                authenticator=authenticator, allowed_machine_identities=allowed_machine_identities)
            step = claim["step_material"]
            args = step["arguments"]
            need(outcome is None and not os.path.lexists(path / "revoked.json")
                 and not any(path.glob("rolled-back-*.json")) and not any(path.glob("not-started-*.json"))
                 and step.get("capability_name") == "identity.dnsfilter.recover"
                 and step.get("capability_version") == "1.0.0"
                 and (args.get("action_id"), args.get("scope_schema_id")) ==
                     ("RECOVER-EXACT-DNSFILTER-IDENTITY", "dnsfilter-identity-recovery-v1"),
                 "DNSFILTER_RECEIPT_CLAIM_NOT_ACTIVE")
            intent = self._read(path / ("dnsfilter-create-intent-" + str(step_index) + ".json"))
            expected_intent = {"schema_version": "1.0", "approval_id": approval_id,
                "step_index": step_index, "claim_id": claim["claim_id"],
                "plan_fingerprint": claim["plan_fingerprint"],
                "owner_evidence_sha256": claim["owner_evidence_sha256"],
                "capability_name": "identity.dnsfilter.recover", "capability_version": "1.0.0",
                "action_id": args["action_id"], "scope_schema_id": args["scope_schema_id"],
                "candidate_sha": args["candidate_sha"], "rollback_sha": args["rollback_sha"],
                "native_profile_sha256": args["native_profile_sha256"],
                "native_verifier_sha256": args["native_verifier_sha256"],
                "scope_sha256": args["scope_sha256"], "manifest_sha256": args["manifest_sha256"],
                "status": "creation_reserved_outcome_unknown"}
            need(intent == expected_intent, "DNSFILTER_RECEIPT_INTENT_CHANGED")
            receipt = self._read(path / ("dnsfilter-mount-observation-" + str(step_index) + ".json"))
            expected_fields = {"schema_version", "kind", "approval_id", "step_index", "claim_id",
                "plan_fingerprint", "owner_evidence_sha256", "scope_sha256", "manifest_sha256",
                "native_profile_sha256", "native_verifier_sha256", "candidate_sha", "rollback_sha", "source_identity",
                "role_source_identity", "container_ids", "terminal"}
            source = receipt.get("source_identity")
            role_source = receipt.get("role_source_identity")
            ids = {"jason-runtime": args.get("runtime_container_id"),
                   "jason-mcp-pilot": args.get("mcp_container_id")}
            need(set(receipt) == expected_fields and receipt.get("schema_version") == "1.0"
                 and receipt.get("kind") == "dnsfilter-mount-observation"
                 and receipt.get("terminal") is False
                 and all(receipt.get(key) == claim[key] for key in
                         ("approval_id", "step_index", "claim_id", "plan_fingerprint", "owner_evidence_sha256"))
                 and all(receipt.get(key) == args[key] for key in
                         ("scope_sha256", "manifest_sha256", "native_profile_sha256", "native_verifier_sha256",
                          "candidate_sha", "rollback_sha"))
                 and isinstance(source, list) and len(source) == 5
                 and all(type(value) is int and value >= 0 for value in source)
                 and isinstance(role_source, list) and len(role_source) == 5
                 and all(type(value) is int and value >= 0 for value in role_source)
                 and all(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None
                         for value in ids.values()) and receipt.get("container_ids") == ids,
                 "DNSFILTER_NATIVE_MOUNT_RECEIPT_SCOPE")
            from tools import jason_boot_recovery as boot
            if self.production:
                from tools import owner_objective_root_worker as worker
                from tools import dnsfilter_boot_controller_measurement as measurement
                trusted = Path("/usr/local/lib/jason/owner-objective/trusted")
                boot_name = "tools/jason_boot_recovery.py"
                measure_name = "tools/dnsfilter_boot_controller_measurement.py"
                need(Path(worker.__file__).resolve() == trusted / "tools/owner_objective_root_worker.py"
                     and Path(boot.__file__).resolve() == trusted / boot_name
                     and Path(measurement.__file__).resolve() == trusted / measure_name,
                     "DNSFILTER_NATIVE_VERIFIER_CUSTODY")
                config = json.loads(worker.root_read(worker.CONFIG, 0o600))
                files = worker.verify_code_closure(config)
                verifier_sha = args["native_verifier_sha256"]
                need(files.get(boot_name) == verifier_sha and measure_name in files
                     and "tools/owner_objective_root_worker.py" in files,
                     "DNSFILTER_NATIVE_VERIFIER_CLOSURE")
                measured = measurement.inspect_boot_controller()
                need(measured.get("sha256") == verifier_sha, "DNSFILTER_NATIVE_VERIFIER_INSTALLED")
                # A distinct identity-recovery admission is required. The
                # current anchor does not yet expose it; an unrelated release
                # or maintenance admission must never be substituted.
                admission = worker.anchor_call("dnsfilter-identity-admission")
                need(admission == {"action_id": "RECOVER-EXACT-DNSFILTER-IDENTITY",
                     "scope_schema_id": "dnsfilter-identity-recovery-v1",
                     "capability_name": "identity.dnsfilter.recover", "capability_version": "1.0.0"},
                     "DNSFILTER_NATIVE_VERIFIER_ADMISSION")
            try:
                verified = boot.inspect_dnsfilter_mount_receipt_under_plan_lock(claim, receipt)
            except Exception as exc:
                raise TeamsObjectiveDenied("TEAMS_OBJECTIVE_DNSFILTER_NATIVE_MOUNT_RECEIPT_UNVERIFIED") from exc
            need(verified is True, "DNSFILTER_NATIVE_MOUNT_RECEIPT_UNVERIFIED")
            return {"status": "dnsfilter_mount_receipt_rechecked_nonterminal",
                    "approval_id": approval_id, "step_index": step_index, "claim_id": claim["claim_id"]}

    @staticmethod
    def _validate_not_started(claim, outcome, enrollment, decision=None):
        scope = enrollment["material"]["scope"]
        args = claim["step_material"]["arguments"]
        expected = dict(status="verified_not_started",
            **{k: claim[k] for k in ("approval_id","plan_fingerprint","step_index","claim_id")},
            **{k: args[k] for k in ("candidate_sha","scope_sha256","manifest_sha256")},
            scope_expires_at=scope["expires_at"], verified_at=outcome.get("verified_at"))
        # Existing expiry-only receipts retain their original interpretation.
        # A typed native reader may also prove a consumed transaction reached
        # a durable terminal failure before any effects. Its exact result is
        # evidence of failure, never renewed authority or a retry budget.
        native_result = outcome.get("native_result_sha256")
        if "native_result_sha256" in outcome:
            expected["native_result_sha256"] = native_result
            valid_time = (isinstance(native_result, str)
                and re.fullmatch(r"[0-9a-f]{64}", native_result) is not None
                and isinstance(decision, dict)
                and timestamp(outcome["verified_at"]) >= timestamp(decision["verified_at"]))
        else:
            valid_time = timestamp(outcome["verified_at"]) >= timestamp(scope["expires_at"])
        need(outcome == expected and valid_time, "NATIVE_NO_EFFECT_RECEIPT")
        return outcome

    @staticmethod
    def _validate_rolled_back(claim, outcome, decision):
        args = claim["step_material"]["arguments"]
        expected = dict(status="verified_rolled_back",
            **{k: claim[k] for k in ("approval_id","plan_fingerprint","step_index","claim_id")},
            **{k: args[k] for k in ("candidate_sha","scope_sha256","manifest_sha256")},
            native_result_sha256=outcome.get("native_result_sha256"),
            verified_at=outcome.get("verified_at"))
        need(outcome == expected and isinstance(expected["native_result_sha256"],str)
             and re.fullmatch(r"[0-9a-f]{64}",expected["native_result_sha256"])
             and timestamp(outcome["verified_at"]) >= timestamp(decision["verified_at"]),
             "NATIVE_ROLLBACK_RECEIPT")
        return outcome

    def complete_verified_rollback(self, *, approval_id, step_index, at, native_proof):
        """Retain exact independently verified rollback, not a successful action.

        Only the installed typed consumer calls this after authenticating the
        historical signed claim and restoring its complete before-image.
        """
        path = self._plan(approval_id)
        with self._locked(path):
            claim = self._read(path / ("claim-" + str(step_index) + ".json"))
            need(claim["approval_id"] == approval_id and claim["step_index"] == step_index,
                 "NATIVE_ROLLBACK_CLAIM")
            target = path / ("rolled-back-" + str(step_index) + ".json")
            need(not any(os.path.lexists(path / (prefix+str(step_index)+".json"))
                         for prefix in ("outcome-","not-started-")),
                 "NATIVE_CONFLICTING_TERMINAL_RECEIPTS")
            decision = self._read(path/"verified-decision.json")
            if os.path.lexists(target):
                return self._validate_rolled_back(claim,self._read(target),decision)
            digest = native_proof(claim)
            args = claim["step_material"]["arguments"]
            record = dict(status="verified_rolled_back",
                **{k:claim[k] for k in ("approval_id","plan_fingerprint","step_index","claim_id")},
                **{k:args[k] for k in ("candidate_sha","scope_sha256","manifest_sha256")},
                native_result_sha256=digest,verified_at=at.isoformat())
            self._validate_rolled_back(claim,record,decision)
            _atomic_json(target,record)
            return record

    def complete_expired_unattempted(self, *, approval_id, step_index, at, native_proof):
        """Close an expired claim as NOT EXECUTED, never as success.

        This port is reached only after historical original Teams signature
        verification. The native proof owns the host locks and checks the
        exact write-ahead boundary and original live state. The expired
        decision cannot authorize an effect, including after clock rollback.
        """
        path = self._plan(approval_id)
        with self._locked(path):
            enrollment = self._enrollment(path)
            if at < timestamp(enrollment["material"]["scope"]["expires_at"]):
                return None
            claim = self._read(path / ("claim-" + str(step_index) + ".json"))
            need(claim["approval_id"] == approval_id and claim["step_index"] == step_index,
                 "NATIVE_NO_EFFECT_CLAIM")
            target = path / ("not-started-" + str(step_index) + ".json")
            success = path / ("outcome-" + str(step_index) + ".json")
            need(not os.path.lexists(path / ("rolled-back-"+str(step_index)+".json")),
                 "NATIVE_CONFLICTING_TERMINAL_RECEIPTS")
            if os.path.lexists(success):
                need(not os.path.lexists(target), "NATIVE_CONFLICTING_TERMINAL_RECEIPTS")
                return None
            if os.path.lexists(target):
                return self._validate_not_started(claim,self._read(target),enrollment,
                    self._read(path / "verified-decision.json"))
            if native_proof(claim) is not True:
                return None
            args = claim["step_material"]["arguments"]
            record = dict(status="verified_not_started",
                **{k:claim[k] for k in ("approval_id","plan_fingerprint","step_index","claim_id")},
                **{k:args[k] for k in ("candidate_sha","scope_sha256","manifest_sha256")},
                scope_expires_at=enrollment["material"]["scope"]["expires_at"],
                verified_at=at.isoformat())
            self._validate_not_started(claim,record,enrollment)
            _atomic_json(target,record)
            return record

    def complete_from_native_readback(
        self, *, approval_id: str, step_index: int,
        native_readback: Callable[[dict], Mapping[str, Any]],
    ) -> dict:
        """An installed native reader owns the outcome; request JSON cannot supply it."""
        path = self._plan(approval_id)
        with self._locked(path):
            claim = self._read(path / ("claim-" + str(step_index) + ".json"))
            need(claim["approval_id"] == approval_id and claim["step_index"] == step_index,
                 "NATIVE_OUTCOME_CLAIM_SCOPE")
            success = path / ("outcome-" + str(step_index) + ".json")
            no_effect = path / ("not-started-" + str(step_index) + ".json")
            rolled_back = path / ("rolled-back-" + str(step_index) + ".json")
            need(sum(os.path.lexists(target) for target in
                     (success, no_effect, rolled_back)) <= 1,
                 "NATIVE_CONFLICTING_TERMINAL_RECEIPTS")
            # Duplicate completion observes the original immutable result.
            # It neither runs a native callback again nor renews authority.
            if os.path.lexists(rolled_back):
                return self._validate_rolled_back(claim, self._read(rolled_back),
                    self._read(path / "verified-decision.json"))
            if os.path.lexists(no_effect):
                return self._validate_not_started(claim, self._read(no_effect),
                    self._enrollment(path), self._read(path / "verified-decision.json"))
            outcome = dict(native_readback(claim))
            if outcome.get("status") in ("verified_rolled_back", "verified_not_started"):
                # The native callback runs under this lock. Do not call the
                # public completion methods, which acquire the same lock.
                need(not os.path.lexists(path / ("outcome-" + str(step_index) + ".json")),
                     "NATIVE_CONFLICTING_TERMINAL_RECEIPTS")
                decision = self._read(path / "verified-decision.json")
                if outcome["status"] == "verified_rolled_back":
                    self._validate_rolled_back(claim, outcome, decision)
                    prefix = "rolled-back-"
                else:
                    # Only independently proved native terminal failure can
                    # close before expiry; expiry-only proof has its own port.
                    need("native_result_sha256" in outcome, "NATIVE_TERMINAL_RESULT_REQUIRED")
                    enrollment = self._enrollment(path)
                    need("scope_expires_at" not in outcome, "NATIVE_TERMINAL_EXPIRY_FROM_ROOT")
                    outcome["scope_expires_at"] = enrollment["material"]["scope"]["expires_at"]
                    self._validate_not_started(claim, outcome, enrollment, decision)
                    prefix = "not-started-"
                _atomic_json(path / (prefix + str(step_index) + ".json"), outcome)
                return outcome
            self._validate_outcome(claim,outcome)
            target = path / ("outcome-" + str(step_index) + ".json")
            if target.exists():
                need(self._read(target) == outcome, "NATIVE_OUTCOME_CHANGED")
            else:
                _atomic_json(target, outcome)
            return outcome

    def status(self, *, approval_id: str) -> dict:
        path = self._plan(approval_id)
        with self._locked(path):
            enrollment = self._read(path / "enrollment.json")
            completed = 0
            for index in range(len(enrollment["material"]["requests"])):
                if not (path / ("outcome-" + str(index) + ".json")).exists():
                    break
                outcome = self._read(path / ("outcome-" + str(index) + ".json"))
                claim = self._read(path / ("claim-" + str(index) + ".json"))
                need(outcome["status"] == "verified" and outcome["claim_id"] == claim["claim_id"],
                     "NATIVE_STATUS_CHANGED")
                completed += 1
            count = len(enrollment["material"]["requests"])
            no_effect = path / ("not-started-" + str(completed) + ".json")
            terminal_no_effect = os.path.lexists(no_effect)
            rollback=path / ("rolled-back-"+str(completed)+".json")
            terminal_rollback=os.path.lexists(rollback)
            need(not (terminal_no_effect and terminal_rollback),"NATIVE_CONFLICTING_TERMINAL_RECEIPTS")
            if terminal_rollback:
                self._validate_rolled_back(self._read(path / ("claim-"+str(completed)+".json")),
                    self._read(rollback),self._read(path/"verified-decision.json"))
            if terminal_no_effect:
                self._validate_not_started(self._read(path / ("claim-" + str(completed) + ".json")),
                    self._read(no_effect), enrollment, self._read(path/"verified-decision.json"))
            indeterminate = (path / ("claim-" + str(completed) + ".json")).exists()
            return dict(approval_id=approval_id, plan_fingerprint=enrollment["plan_fingerprint"],
                completed_steps=completed, total_steps=count,
                state=("revoked" if (path / "revoked.json").exists() else
                       "verified_complete" if completed == count else
                       "verified_not_started" if terminal_no_effect else
                       "verified_rolled_back" if terminal_rollback else
                       "indeterminate" if indeterminate else "awaiting_step"))

    def revoke_from_root(self, *, approval_id: str, verified_revocation_sha256: str) -> None:
        """Only the installed authenticated revocation handler may invoke this."""
        need(type(verified_revocation_sha256) is str
             and re.fullmatch(r"[0-9a-f]{64}", verified_revocation_sha256) is not None,
             "REVOCATION_EVIDENCE")
        path = self._plan(approval_id)
        with self._locked(path):
            _atomic_json(path / "revoked.json", {
                "approval_id": approval_id,
                "verified_revocation_sha256": verified_revocation_sha256,
            })
