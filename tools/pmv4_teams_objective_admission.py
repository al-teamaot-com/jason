"""Verify one original Teams decision against a root-enrolled exact objective.

This adapter reuses the existing Teams signature and canonical plan format.
It does not issue an Owner credential or execute a release. Only an installed
root consumer may load enrollment, policy, revocation and prior-step facts.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
import hmac
import json
import re
from typing import Any, Callable, Mapping

TENANT = "f7054323-d52b-4863-8c2f-1898f0b6077c"
LICENSED_OWNER = "bee80bdc-ffb0-4c50-b453-c09d4d411f5f"
_HEX = re.compile(r"[0-9a-f]{64}\Z")
_CHALLENGE = re.compile(r"[0-9a-f]{48}\Z")
_APPROVAL = re.compile(r"planapproval-(?:objective-)?[0-9a-f]{32}\Z")
_REQUEST_FIELDS = frozenset({
    "schema_version", "approval_id", "plan_fingerprint", "material",
    "card_instance_challenge", "provider_message_id", "staged_at",
})
_CAPABILITIES = frozenset({
    "release.documentation.publisher.restore",
    "release.documentation.publisher.verify",
})
_ARGS = frozenset({
    "component_id", "candidate_sha", "rollback_sha", "scope_sha256",
    "manifest_sha256", "freeze_sha256", "hold_sha256",
})
_SHA = re.compile(r"[0-9a-f]{40}\Z")


class TeamsObjectiveDenied(PermissionError):
    pass


def need(value: bool, code: str) -> None:
    if not value:
        raise TeamsObjectiveDenied("TEAMS_OBJECTIVE_" + code)


def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode()


def plan_digest(material: Any) -> str:
    # Match the existing PlanRequestRepository fingerprint byte for byte.
    return sha256(json.dumps(material, sort_keys=True, separators=(",", ":"),
                             ensure_ascii=True, allow_nan=False).encode()).hexdigest()


def timestamp(value: Any) -> datetime:
    try:
        at = datetime.fromisoformat(value)
        need(at.tzinfo is not None and at.utcoffset() is not None, "NAIVE_TIME")
        return at
    except (ValueError, TypeError) as exc:
        raise TeamsObjectiveDenied("TEAMS_OBJECTIVE_INVALID_TIME") from exc


@dataclass(frozen=True, slots=True)
class VerifiedTeamsObjective:
    approval_id: str
    plan_fingerprint: str
    owner_oid: str
    owner_identity_id: str
    evidence_sha256: str
    decided_at: datetime
    expires_at: datetime

    def claim_id(self, index: int, material: Mapping[str, Any]) -> str:
        return sha256(canonical({
            "approval_id": self.approval_id,
            "plan_fingerprint": self.plan_fingerprint,
            "step_index": index,
            "step_material": material,
        })).hexdigest()


@dataclass(frozen=True, slots=True)
class ReviewedNativeProfile:
    """Exact Root-owned native operation contract, not a permission grant.

    An installed typed native handler must construct this from its independently
    verified manifest and protected registration. No caller supplies handlers,
    shell commands, paths, grants or a different approval authority.
    """
    component_id: str
    policy_digest: str
    title: str
    impact: str
    exclusions: str
    # An ordered list of exact registered capability/version/argument tuples.
    steps: tuple[Mapping[str, Any], ...]
    maximum_lifetime_seconds: int = 3600

    def material(self) -> dict:
        need(type(self.component_id) is str and re.fullmatch(
            r"[a-z][a-z0-9-]{0,79}", self.component_id) is not None,
            "NATIVE_PROFILE_COMPONENT")
        need(type(self.policy_digest) is str and _HEX.fullmatch(self.policy_digest),
             "NATIVE_PROFILE_POLICY")
        for value in (self.title, self.impact, self.exclusions):
            need(type(value) is str and 0 < len(value.strip()) <= 800,
                 "NATIVE_PROFILE_PRESENTATION")
        need(type(self.maximum_lifetime_seconds) is int
             and 300 <= self.maximum_lifetime_seconds <= 86400,
             "NATIVE_PROFILE_LIFETIME")
        need(isinstance(self.steps, tuple) and 1 <= len(self.steps) <= 12,
             "NATIVE_PROFILE_STEPS")
        material = []
        for step in self.steps:
            need(isinstance(step, Mapping) and set(step) ==
                 {"capability_name", "capability_version", "arguments"},
                 "NATIVE_PROFILE_STEP_SCHEMA")
            name, version, args = (step["capability_name"], step["capability_version"],
                                   step["arguments"])
            need(type(name) is str and re.fullmatch(
                r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*){1,10}", name)
                 and type(version) is str and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version),
                 "NATIVE_PROFILE_CAPABILITY")
            need(isinstance(args, Mapping)
                 and {"component_id", "candidate_sha", "rollback_sha",
                      "scope_sha256", "manifest_sha256"} <= set(args)
                 and "native_profile_sha256" not in args
                 and args["component_id"] == self.component_id
                 and all(type(args[k]) is str and _SHA.fullmatch(args[k])
                         for k in ("candidate_sha", "rollback_sha"))
                 and (args["candidate_sha"] != args["rollback_sha"] or (
                     name == "release.approval.maintenance.refresh" and version == "2.0.0"
                     and (args.get("action_id"),args.get("scope_schema_id")) in (
                         ("ENROLL-EXACT-FINITE-CLIENT-AUTHORITY","authority-enrollment-v1"),
                         ("ENROLL-EXACT-JSON-PLAYBOOK-ADMINISTRATION","json-playbook-admin-enrollment-v1"),
                         ("PUBLISH-EXACT-REGISTERED-JSON-SELECTION","registered-json-selection-v1"))) or (
                     name == "release.production.native.promote" and version == "2.0.0"
                     and self.component_id == "coordinated-release"
                     and (args.get("action_id"), args.get("scope_schema_id")) in (
                         ("ALIGN-EXACT-JSON-REGISTRY-CONSUMERS", "json-registry-consumer-alignment-v1"),
                         ("PUBLISH-EXACT-EXTERNAL-TICKET-JSON-SELECTION", "external-ticket-json-selection-v1"))))
                 and all(type(args[k]) is str and _HEX.fullmatch(args[k])
                         for k in ("scope_sha256", "manifest_sha256")),
                 "NATIVE_PROFILE_ARTIFACTS")
            # Native scope manifests carry the actual operation material.
            # Approval registration is restricted to exact artifact/identity
            # bindings, never caller commands, scripts, URLs or raw secrets.
            base = {"component_id", "candidate_sha", "rollback_sha",
                    "scope_sha256", "manifest_sha256"}
            for key in set(args) - base:
                value = args[key]
                need(type(key) is str and type(value) is str and (
                    (re.fullmatch(r"[a-z][a-z0-9_]{0,63}_sha256", key)
                     and _HEX.fullmatch(value)) or
                    (re.fullmatch(r"[a-z][a-z0-9_]{0,63}_id", key)
                     and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}", value))),
                    "NATIVE_PROFILE_BINDING_FIELD")
            material.append({"capability_name": name, "capability_version": version,
                             "arguments": dict(args)})
        value = {"component_id": self.component_id, "policy_digest": self.policy_digest,
                 "title": self.title, "impact": self.impact, "exclusions": self.exclusions,
                 "maximum_lifetime_seconds": self.maximum_lifetime_seconds,
                 "steps": material}
        need(len(canonical(value)) <= 32768, "NATIVE_PROFILE_SIZE")
        return value

    @property
    def sha256(self) -> str:
        return plan_digest(self.material())

    def expected_steps(self) -> tuple[dict, ...]:
        material = self.material()
        digest = plan_digest(material)
        return tuple({**step, "arguments": {**step["arguments"],
                      "native_profile_sha256": digest}} for step in material["steps"])


def resolve_registered_profile(steps, *, profiles, policy_digest, allowed_components):
    """Exactly one trusted registration must match the whole ordered plan."""
    need(isinstance(profiles, tuple) and 0 < len(profiles) <= 32
         and all(isinstance(profile, ReviewedNativeProfile) for profile in profiles),
         "NATIVE_PROFILE_REGISTRY")
    observed = tuple({k: step.get(k) for k in
                     ("capability_name", "capability_version", "arguments")}
                     for step in steps)
    matches = [profile for profile in profiles
               if profile.policy_digest == policy_digest
               and profile.component_id in allowed_components
               and profile.expected_steps() == observed]
    need(len(matches) == 1, "NATIVE_PROFILE_EXACT_MATCH")
    return matches[0]


def validate_enrollment(enrollment: Mapping[str, Any], *, policy_digest: str,
                        allowed_components: frozenset[str],
                        delivery_required: bool = True,
                        registered_profiles: tuple[ReviewedNativeProfile, ...] | None = None
                        ) -> tuple[dict, tuple[dict, ...]]:
    need(isinstance(enrollment, Mapping) and set(enrollment) == _REQUEST_FIELDS,
         "ENROLLMENT_SCHEMA")
    need(enrollment["schema_version"] == "1.0"
         and isinstance(enrollment["approval_id"], str)
         and _APPROVAL.fullmatch(enrollment["approval_id"]) is not None,
         "ENROLLMENT_ID")
    need(isinstance(enrollment["card_instance_challenge"], str)
         and _CHALLENGE.fullmatch(enrollment["card_instance_challenge"]) is not None,
         "ENROLLMENT_CHALLENGE")
    message = enrollment["provider_message_id"]
    if delivery_required:
        need(type(message) is str and 1 <= len(message) <= 256
             and not message.startswith("accepted:") and not any(c.isspace() for c in message),
             "UNVERIFIED_PROVIDER_MESSAGE")
    else:
        need(message is None, "UNDELIVERED_ENROLLMENT_HAS_MESSAGE")
    material = enrollment["material"]
    need(isinstance(material, dict) and set(material) == {"requests", "scope"}
         and len(canonical(material)) <= 65536, "MATERIAL_SCHEMA")
    need(plan_digest(material) == enrollment["plan_fingerprint"],
         "MATERIAL_FINGERPRINT")
    scope = material["scope"]
    need(isinstance(scope, dict)
         and set(scope) == {"plan_id", "organization_id", "policy_digest",
                            "allowed_capabilities", "allowed_clients", "max_risk",
                            "production_allowed", "expires_at"}
         and scope["organization_id"] == "aot"
         and scope["plan_id"] == "plan-" + enrollment["approval_id"]
         and scope["policy_digest"] == policy_digest
         and scope["production_allowed"] is True
         and scope["allowed_clients"] == []
         and type(scope["max_risk"]) is int and scope["max_risk"] == 3,
         "ROOT_POLICY_OR_SCOPE")
    steps = material["requests"]
    need(isinstance(steps, list) and 1 <= len(steps) <= 12
         and all(isinstance(s, dict) for s in steps), "STEP_COUNT")
    need(all(type(s.get("capability_name")) is str
             and type(s.get("execution_id")) is str and s["execution_id"]
             and type(s.get("principal_id")) is str and s["principal_id"] for s in steps),
         "STEP_IDENTIFIERS")
    need(scope["allowed_capabilities"] == sorted({s["capability_name"] for s in steps}),
         "CAPABILITY_SCOPE")
    need(len({s.get("execution_id") for s in steps}) == len(steps),
         "DUPLICATE_EXECUTION_ID")
    requesters = {s.get("principal_id") for s in steps}
    need(len(requesters) == 1 and all(type(s) is str and s for s in requesters),
         "REQUESTER_SCOPE")
    profile = None if registered_profiles is None else resolve_registered_profile(
        steps, profiles=registered_profiles, policy_digest=policy_digest,
        allowed_components=allowed_components)
    for step in steps:
        need(step.get("organization_id") == "aot" and step.get("client_id") is None
             and step.get("requester_kind") == "service"
             and step.get("permission_mode") == "execute"
             and step.get("requested_mode") == "deterministic"
             and step.get("orchestration_mode") == "execute"
             and step.get("risk") == "critical"
             and step.get("authority_allowed") is False
             and step.get("approval_present") is False
             and step.get("authority_context_id") is None
             and step.get("approval_id") is None
             and (profile is not None or
                  (step.get("capability_name") in _CAPABILITIES
                   and step.get("capability_version") == "1.0.0")),
             "UNREVIEWED_STEP")
        args = step.get("arguments")
        if profile is not None:
            # Whole ordered material already matched the Root-owned profile.
            # Common requester, tenant, authority, risk and execution checks
            # above still apply to every step.
            continue
        need(isinstance(args, dict) and set(args) == _ARGS
             and args["component_id"] in allowed_components
             and all(type(args[k]) is str and _SHA.fullmatch(args[k]) is not None
                     for k in ("candidate_sha", "rollback_sha"))
             and args["candidate_sha"] != args["rollback_sha"]
             and all(type(args[k]) is str and _HEX.fullmatch(args[k]) is not None
                     for k in ("scope_sha256", "manifest_sha256", "freeze_sha256", "hold_sha256")),
             "EXACT_ARTIFACT_SCOPE")
    staged, expires = timestamp(enrollment["staged_at"]), timestamp(scope["expires_at"])
    maximum = 86400 if profile is None else profile.maximum_lifetime_seconds
    need(timedelta(0) < expires - staged <= timedelta(seconds=maximum), "PLAN_LIFETIME")
    return scope, tuple(steps)


def verify_original_teams_decision(
    *, enrollment: Mapping[str, Any], signed_envelope: Mapping[str, Any],
    authenticator: Any, allowed_machine_identities: frozenset[str],
    policy_digest: str, allowed_components: frozenset[str],
    current_owner_identity: Callable[[str, str], str | None],
    at: datetime, previously_verified_at: datetime | None = None,
    registered_profiles: tuple[ReviewedNativeProfile, ...] | None = None,
) -> VerifiedTeamsObjective:
    """Root must supply its immutable enrollment and prior verification time.

    A signature is checked against the original decision time after enrollment;
    the root-owned record, current identity, policy and plan expiry remain live.
    No unsigned ledger row or caller-supplied prior-step list is authority.
    """
    need(isinstance(at, datetime) and at.tzinfo is not None, "CURRENT_TIME")
    scope, _ = validate_enrollment(enrollment, policy_digest=policy_digest,
                                   allowed_components=allowed_components,
                                   registered_profiles=registered_profiles)
    need(timestamp(enrollment["staged_at"]) <= at < timestamp(scope["expires_at"]),
         "PLAN_EXPIRED_OR_FUTURE")
    need(isinstance(signed_envelope, Mapping)
         and len(canonical(signed_envelope)) <= 65536, "SIGNED_RESPONSE_BOUND")
    try:
        machine = authenticator.authenticate(signed_envelope)
    except Exception as exc:
        raise TeamsObjectiveDenied("TEAMS_OBJECTIVE_GATEWAY_SIGNATURE") from exc
    need(machine in allowed_machine_identities, "GATEWAY_NOT_REGISTERED")
    envelope = signed_envelope
    identity = envelope.get("transport_identity")
    interaction = envelope.get("interaction")
    need(envelope.get("kind") == "conversation.turn"
         and envelope.get("channel") == "msteams"
         and isinstance(identity, dict) and isinstance(interaction, dict),
         "SIGNED_RESPONSE_SCHEMA")
    need(identity.get("microsoft_tenant_id") == TENANT
         and identity.get("microsoft_object_id") == LICENSED_OWNER
         and identity.get("authentication_assurance") == "botframework-authenticated",
         "OWNER_IDENTITY")
    owner = current_owner_identity(TENANT, LICENSED_OWNER)
    need(type(owner) is str and bool(owner), "CURRENT_OWNER_INACTIVE")
    need(interaction.get("kind") == "approval.submit"
         and interaction.get("approval_id") == enrollment["approval_id"]
         and interaction.get("decision") == "approve"
         and interaction.get("channel_response_id") == envelope.get("message_id")
         and type(envelope.get("message_id")) is str and bool(envelope["message_id"])
         and type(envelope.get("conversation_id")) is str and bool(envelope["conversation_id"]),
         "EXACT_APPROVAL_RESPONSE")
    selections = interaction.get("selections")
    need(isinstance(selections, dict) and set(selections) == {"card_challenge"}
         and type(selections["card_challenge"]) is str
         and hmac.compare_digest(selections["card_challenge"],
                                 enrollment["card_instance_challenge"]),
         "ORIGINAL_CARD_CHALLENGE")
    # This SDK-authenticated field must be outside editable card selections.
    need(interaction.get("callback_reply_to_id") == enrollment["provider_message_id"],
         "ORIGINAL_PROVIDER_MESSAGE_LINK")
    issued, expires = timestamp(envelope.get("issued_at")), timestamp(envelope.get("expires_at"))
    verified_at = at if previously_verified_at is None else previously_verified_at
    need(isinstance(verified_at, datetime) and verified_at.tzinfo is not None
         and timestamp(enrollment["staged_at"]) <= issued <= verified_at
         and issued <= verified_at < expires
         and timedelta(0) < expires - issued <= timedelta(seconds=180)
         and timedelta(0) <= verified_at - issued <= timedelta(seconds=120)
         and verified_at <= at,
         "DECISION_FRESHNESS")
    return VerifiedTeamsObjective(
        enrollment["approval_id"], enrollment["plan_fingerprint"], LICENSED_OWNER,
        owner, sha256(canonical({k: v for k, v in envelope.items() if k != "signature"})).hexdigest(),
        verified_at, timestamp(scope["expires_at"]),
    )
