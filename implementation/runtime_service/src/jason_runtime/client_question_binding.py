"""Immutable JSON identities for the existing client-question lifecycle ledger.

These identities are evidence bindings, never approval, provider or resume
authority. A verified reply still needs a real originating JSON continuation.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import json
import re
from typing import Mapping


class ClientQuestionBindingError(ValueError):
    pass


def _need(value, reason):
    if not value:
        raise ClientQuestionBindingError("CLIENT_QUESTION_JSON_" + reason)


def canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False)


def digest(value) -> str:
    return sha256(canonical(value).encode("utf-8")).hexdigest()


def aware_timestamp(value: str) -> datetime:
    _need(isinstance(value, str) and len(value) <= 64, "TIMESTAMP_REQUIRED")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ClientQuestionBindingError("CLIENT_QUESTION_JSON_TIMESTAMP_REQUIRED") from exc
    _need(parsed.tzinfo is not None and parsed.utcoffset() is not None, "AWARE_TIMESTAMP_REQUIRED")
    return parsed


def _name(value, maximum=160):
    return (isinstance(value, str) and 1 <= len(value) <= maximum
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9:_.-]*", value) is not None)


def _hash(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


@dataclass(frozen=True, slots=True)
class JsonQuestionRunIdentity:
    playbook_id: str
    version: str
    fingerprint: str
    activation_actor: str
    activation_at: str
    run_id: str
    step_id: str

    def __post_init__(self):
        _need(all(_name(value) for value in (self.playbook_id, self.version,
            self.run_id, self.step_id)), "EXACT_RUN_IDENTITY_REQUIRED")
        # Registry actor identities may be an email or qualified principal.
        # Retain the exact value, rather than narrowing them to step-name syntax.
        _need(isinstance(self.activation_actor, str)
              and 1 <= len(self.activation_actor) <= 256
              and self.activation_actor == self.activation_actor.strip()
              and all(character.isprintable() for character in self.activation_actor),
              "EXACT_ACTIVATION_ACTOR_REQUIRED")
        _need(_hash(self.fingerprint), "DOCUMENT_FINGERPRINT_REQUIRED")
        aware_timestamp(self.activation_at)

    def material(self):
        return {key: getattr(self, key) for key in self.__dataclass_fields__}

    @classmethod
    def from_material(cls, value):
        _need(isinstance(value, Mapping) and set(value) == set(cls.__dataclass_fields__), "RUN_FIELDS")
        return cls(**dict(value))


@dataclass(frozen=True, slots=True)
class ClientQuestionJsonBinding:
    run: JsonQuestionRunIdentity
    client_id: int
    ticket_id: int
    selection_sha256: str
    catalog_sha256: str
    aging_review_seconds: int
    origin: JsonQuestionRunIdentity | None = None
    origin_resume_step: str | None = None

    def __post_init__(self):
        _need(type(self.run) is JsonQuestionRunIdentity
              and self.run.playbook_id == "client_information_request"
              and self.run.step_id == "send_question", "EXACT_QUESTION_RUN_REQUIRED")
        _need(all(type(value) is int and 0 < value <= 2**63 - 1
                  for value in (self.client_id, self.ticket_id)), "EXACT_TARGET_REQUIRED")
        _need(_hash(self.selection_sha256) and _hash(self.catalog_sha256), "EXACT_MATERIAL_HASH_REQUIRED")
        # The value comes from the immutable reviewed JSON state-model policy.
        _need(type(self.aging_review_seconds) is int
              and 60 <= self.aging_review_seconds <= 30 * 24 * 60 * 60, "AGING_BOUND_REQUIRED")
        if self.origin is None:
            _need(self.origin_resume_step is None, "ORIGIN_REQUIRED")
        else:
            _need(type(self.origin) is JsonQuestionRunIdentity
                  and self.origin.playbook_id != self.run.playbook_id
                  and self.origin.run_id != self.run.run_id
                  and _name(self.origin_resume_step), "EXACT_ORIGIN_REQUIRED")

    def material(self):
        return dict(schema_version="1.0", run=self.run.material(), client_id=self.client_id,
            ticket_id=self.ticket_id, selection_sha256=self.selection_sha256,
            catalog_sha256=self.catalog_sha256, aging_review_seconds=self.aging_review_seconds,
            origin=None if self.origin is None else self.origin.material(),
            origin_resume_step=self.origin_resume_step)

    def encoded(self):
        return canonical(self.material())

    @classmethod
    def decode(cls, raw):
        _need(isinstance(raw, str) and 0 < len(raw.encode("utf-8")) <= 8192, "BINDING_BOUND_REQUIRED")
        def strict(pairs):
            value = {}
            for key, item in pairs:
                _need(key not in value, "DUPLICATE_BINDING_FIELD")
                value[key] = item
            return value
        try:
            value = json.loads(raw, object_pairs_hook=strict)
        except (ValueError, TypeError) as exc:
            raise ClientQuestionBindingError("CLIENT_QUESTION_JSON_BINDING_INVALID") from exc
        _need(isinstance(value, dict) and set(value) == {"schema_version", "run", "client_id", "ticket_id",
            "selection_sha256", "catalog_sha256", "aging_review_seconds", "origin", "origin_resume_step"}
            and value["schema_version"] == "1.0", "BINDING_FIELDS")
        result = cls(run=JsonQuestionRunIdentity.from_material(value["run"]),
            client_id=value["client_id"], ticket_id=value["ticket_id"],
            selection_sha256=value["selection_sha256"], catalog_sha256=value["catalog_sha256"],
            aging_review_seconds=value["aging_review_seconds"],
            origin=None if value["origin"] is None else JsonQuestionRunIdentity.from_material(value["origin"]),
            origin_resume_step=value["origin_resume_step"])
        _need(result.encoded() == raw, "CANONICAL_BINDING_REQUIRED")
        return result


def recipient_digest(*, ticket_id, company_id, contact_id, contact_email):
    _need(all(type(value) is int and 0 < value <= 2**63 - 1
              for value in (ticket_id, company_id, contact_id)), "RECIPIENT_IDENTITY_REQUIRED")
    _need(isinstance(contact_email, str) and contact_email == contact_email.strip().casefold()
          and contact_email.count("@") == 1 and all(contact_email.split("@")), "RECIPIENT_EMAIL_REQUIRED")
    return digest(dict(ticket_id=ticket_id, company_id=company_id,
                       contact_id=contact_id, contact_email=contact_email))
