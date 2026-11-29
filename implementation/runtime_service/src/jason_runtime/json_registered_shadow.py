"""Registry-driven read-only composition for the existing worker.

No scheduler, provider connector, lifecycle writer, or approval issuer.
The worker supplies independently reviewed selections and its existing
client-bound governed read port. Selection never creates execution authority.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
from typing import Mapping

from autonomous_remediation.json_shadow_integration import (
    GovernedJsonShadowIntegration, JsonShadowBoundaryError, SQLiteJsonShadowState,
)
from autonomous_remediation.playbook_store import SQLitePlaybookRegistry

from .autonomy_shadow_runtime import GovernedAutonomyReadPort
from .json_playbook_readonly_preprod import _validate_shadow_document


@dataclass(frozen=True)
class ReviewedShadowSelection:
    """Server-owned exact scope, not inferred from registry content."""
    playbook_id: str
    version: str
    fingerprint: str
    client_id: str
    target_id: str
    allowed_read_capabilities: frozenset[str]

    def __post_init__(self):
        if not all(isinstance(value, str) and value.strip() == value and
                   0 < len(value) <= 128 for value in (
                       self.playbook_id, self.version, self.client_id, self.target_id)):
            raise JsonShadowBoundaryError("REGISTERED_SHADOW_SCOPE_INVALID")
        if not isinstance(self.fingerprint, str) or not re.fullmatch(
                r"[0-9a-f]{64}", self.fingerprint):
            raise JsonShadowBoundaryError("REGISTERED_SHADOW_FINGERPRINT_REQUIRED")


def _read_active(registry_path: Path, selection: ReviewedShadowSelection):
    store = SQLitePlaybookRegistry(registry_path, read_only=True)
    try:
        _, active = store.audited_read_only_snapshot()
        matching = [row for row in active
                    if row.document.playbook_id == selection.playbook_id]
        if not matching:
            return None
        if len(matching) != 1:
            raise JsonShadowBoundaryError("REGISTERED_SHADOW_ACTIVE_AMBIGUOUS")
        row = matching[0]
        doc = row.document
        if (row.state != "active" or not row.activated_by or not row.activated_at or
                doc.version != selection.version or doc.fingerprint != selection.fingerprint):
            raise JsonShadowBoundaryError("REGISTERED_SHADOW_REVIEW_CHANGED")
        # An active registry definition is not an authorization. Only the
        # independently reviewed read-only safety envelope is accepted here.
        _validate_shadow_document(doc, allowed_read_capabilities=selection.allowed_read_capabilities)
        return row
    finally:
        store.close()


class _RegistryBoundReadPort:
    def __init__(self, *, registry_path, selection, read_port, verify_selector,
                 activation_identity):
        self.registry_path = registry_path
        self.selection = selection
        self.client_id = selection.client_id
        self.read_port = read_port
        self.verify_selector = verify_selector
        self.activation_identity = activation_identity

    def require_current(self):
        row = _read_active(self.registry_path, self.selection)
        if row is None:
            raise JsonShadowBoundaryError("REGISTERED_SHADOW_RETIRED")
        if (row.activated_by, row.activated_at) != self.activation_identity:
            raise JsonShadowBoundaryError("REGISTERED_SHADOW_ACTIVATION_CHANGED")
        return row.document

    def execute(self, capability: str, arguments: Mapping[str, Any]):
        self.require_current()
        if capability not in self.selection.allowed_read_capabilities:
            raise JsonShadowBoundaryError("REGISTERED_SHADOW_READ_SCOPE_CHANGED")
        # A trusted worker-owned selector validator checks each derived target,
        # rather than granting arbitrary argument access from JSON metadata.
        if self.verify_selector(self.selection, capability, dict(arguments)) is not True:
            raise JsonShadowBoundaryError("REGISTERED_SHADOW_SELECTOR_DENIED")
        if getattr(self.read_port, "client_id", None) != self.client_id:
            raise JsonShadowBoundaryError("REGISTERED_SHADOW_CLIENT_CHANGED")
        result = self.read_port.execute(capability, arguments)
        # If an approved version is retired/replaced during an in-flight read,
        # discard that result instead of projecting an outdated completion.
        self.require_current()
        return result


class RegisteredJsonShadowRuntime:
    """One in-process registry consumer, callable by the existing worker.

    The caller reloads the reviewed selection from its existing governed
    configuration. A new version needs a new reviewed fingerprint, not new
    Python source. In-flight checkpoint identity never changes silently.
    """
    def __init__(self, *, registry_path: Path, state_path: Path,
                 request_factory, orchestrator, clock):
        self.registry_path = Path(registry_path)
        self.state_path = Path(state_path)
        if (not self.state_path.is_absolute() or self.state_path.is_symlink()
                or self.state_path.parent.is_symlink()
                or self.state_path.resolve() == self.registry_path.resolve()):
            raise JsonShadowBoundaryError("REGISTERED_SHADOW_STATE_PATH_UNTRUSTED")
        self.request_factory = request_factory
        self.orchestrator = orchestrator
        self.clock = clock

    def run(self, *, enabled: bool, selection: ReviewedShadowSelection,
            run_id: str, normalize, verify_selector):
        if enabled is False:
            return None
        if enabled is not True or type(selection) is not ReviewedShadowSelection:
            raise JsonShadowBoundaryError("REGISTERED_SHADOW_EXACT_REVIEW_REQUIRED")
        if not callable(normalize) or not callable(verify_selector):
            raise JsonShadowBoundaryError("REGISTERED_SHADOW_TRUSTED_ADAPTER_REQUIRED")
        row = _read_active(self.registry_path, selection)
        if row is None:
            return None
        doc = row.document
        parent = self.state_path.parent.lstat()
        if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.geteuid()
                or parent.st_mode & 0o022):
            raise JsonShadowBoundaryError("REGISTERED_SHADOW_STATE_PATH_UNTRUSTED")
        if self.state_path.exists() or self.state_path.is_symlink():
            info = self.state_path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or info.st_nlink != 1 or info.st_mode & 0o077):
                raise JsonShadowBoundaryError("REGISTERED_SHADOW_STATE_PATH_UNTRUSTED")
        reads = GovernedAutonomyReadPort(
            request_factory=self.request_factory, orchestrator=self.orchestrator,
            client_id=selection.client_id, policy_id="json-migration-readonly-preprod-v1",
        )
        guarded = _RegistryBoundReadPort(
            registry_path=self.registry_path, selection=selection,
            read_port=reads, verify_selector=verify_selector,
            activation_identity=(row.activated_by, row.activated_at),
        )
        state = SQLiteJsonShadowState(self.state_path)
        try:
            runner = GovernedJsonShadowIntegration(
                document=doc, state=state, read_port=guarded,
                read_capabilities=selection.allowed_read_capabilities,
                normalize=normalize, clock=self.clock,
                checkpoint_binding=sha256(json.dumps(
                    [doc.fingerprint, row.activated_by, row.activated_at],
                    separators=(",", ":")).encode()).hexdigest(),
            )
            result = runner.run(
                run_id=run_id, client_id=selection.client_id, target_id=selection.target_id,
                trusted_seed={"client_id": selection.client_id, "target_id": selection.target_id},
            )
            # Never return a previous successful result for a retired version.
            guarded.require_current()
            return result
        finally:
            state.close()
