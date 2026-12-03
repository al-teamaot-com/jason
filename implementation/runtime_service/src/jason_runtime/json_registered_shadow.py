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


@dataclass(frozen=True)
class ReviewedShadowEntry:
    selection: ReviewedShadowSelection
    enabled: bool
    selector_context: tuple[tuple[str, str], ...]


class ReviewedShadowPolicyFile:
    """Reload independently governed selections, without granting authority.

    No fallback on a missing, malformed, replaced or non-Root-custodied file.
    A disabled entry is retained as a selection, not a request to dispatch the
    legacy implementation. Policy publication is separately governed.
    """
    MAX_BYTES = 131072
    MAX_ENTRIES = 100

    def __init__(self, path: Path, *, trusted_uid: int = 0):
        self.path = Path(path)
        self.trusted_uid = trusted_uid
        if not self.path.is_absolute():
            raise JsonShadowBoundaryError("REGISTERED_SHADOW_POLICY_PATH_INVALID")

    @staticmethod
    def _strict_object(items):
        result = {}
        for key, value in items:
            if key in result:
                raise JsonShadowBoundaryError("REGISTERED_SHADOW_POLICY_DUPLICATE_KEY")
            result[key] = value
        return result

    def entries(self) -> tuple[ReviewedShadowEntry, ...]:
        try:
            parent = self.path.parent.lstat()
            if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != self.trusted_uid
                    or parent.st_mode & 0o022):
                raise JsonShadowBoundaryError("REGISTERED_SHADOW_POLICY_PARENT_UNTRUSTED")
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                before = os.fstat(stream.fileno())
                if (not stat.S_ISREG(before.st_mode)
                        or before.st_uid != self.trusted_uid or before.st_nlink != 1
                        or stat.S_IMODE(before.st_mode) != 0o444
                        or not 0 < before.st_size <= self.MAX_BYTES):
                    raise JsonShadowBoundaryError("REGISTERED_SHADOW_POLICY_UNTRUSTED")
                raw = stream.read(self.MAX_BYTES + 1)
                after = os.fstat(stream.fileno())
                if (len(raw) != before.st_size or before.st_size != after.st_size
                        or before.st_mtime_ns != after.st_mtime_ns
                        or before.st_ctime_ns != after.st_ctime_ns):
                    raise JsonShadowBoundaryError("REGISTERED_SHADOW_POLICY_CHANGED")
        except (OSError, ValueError, UnicodeError) as exc:
            raise JsonShadowBoundaryError("REGISTERED_SHADOW_POLICY_UNAVAILABLE") from exc
        return self.parse_bytes(raw)

    @classmethod
    def parse_bytes(cls, raw: bytes) -> tuple[ReviewedShadowEntry, ...]:
        """Validate proposed bytes without publishing a file or creating authority.

        File consumers still enter through entries(), retaining every existing
        Root-custody check. The separately governed fixed publisher can reuse
        these exact semantics for an immutable candidate before publication.
        """
        if not isinstance(raw, bytes) or not 0 < len(raw) <= cls.MAX_BYTES:
            raise JsonShadowBoundaryError("REGISTERED_SHADOW_POLICY_UNAVAILABLE")
        try:
            data = json.loads(raw, object_pairs_hook=cls._strict_object)
        except (ValueError, UnicodeError) as exc:
            raise JsonShadowBoundaryError("REGISTERED_SHADOW_POLICY_UNAVAILABLE") from exc
        if (not isinstance(data, dict)
                or set(data) != {"schema_version", "organization_id", "entries"}
                or data["schema_version"] != "1.0" or data["organization_id"] != "aot"
                or not isinstance(data["entries"], list)
                or len(data["entries"]) > cls.MAX_ENTRIES):
            raise JsonShadowBoundaryError("REGISTERED_SHADOW_POLICY_SCHEMA_INVALID")
        entries = []
        seen = set()
        for row in data["entries"]:
            if (not isinstance(row, dict) or set(row) != {
                    "playbook_id", "version", "fingerprint", "client_id", "target_id",
                    "allowed_read_capabilities", "enabled", "selector_context"}
                    or type(row["enabled"]) is not bool
                    or not isinstance(row["allowed_read_capabilities"], list)
                    or not 0 < len(row["allowed_read_capabilities"]) <= 32
                    or not all(isinstance(x, str) and re.fullmatch(
                        r"[a-z][a-z0-9_.:-]{2,127}", x)
                        for x in row["allowed_read_capabilities"])
                    or len(set(row["allowed_read_capabilities"])) != len(row["allowed_read_capabilities"])
                    or not isinstance(row["selector_context"], dict)
                    or len(row["selector_context"]) > 16
                    or not all(isinstance(k, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,63}", k)
                               and isinstance(v, str) and v.strip() == v and 0 < len(v) <= 128
                               for k, v in row["selector_context"].items())):
                raise JsonShadowBoundaryError("REGISTERED_SHADOW_POLICY_ENTRY_INVALID")
            selection = ReviewedShadowSelection(
                row["playbook_id"], row["version"], row["fingerprint"],
                row["client_id"], row["target_id"], frozenset(row["allowed_read_capabilities"]))
            key = (selection.playbook_id, selection.target_id)
            if key in seen:
                raise JsonShadowBoundaryError("REGISTERED_SHADOW_POLICY_TARGET_AMBIGUOUS")
            seen.add(key)
            entries.append(ReviewedShadowEntry(
                selection, row["enabled"], tuple(sorted(row["selector_context"].items()))))
        return tuple(entries)

    def legacy_ticket_holds(self) -> dict[int, int]:
        """Exact independently reviewed test-ticket holds, never authority.

        Disabled JSON entries remain held: a disabled or retired test definition
        must not silently reactivate the legacy worker. Removal requires reviewed
        policy publication. Autotask ticket IDs are globally unique; a changed
        company is a conflict, not permission to resume processing.
        """
        return self.ticket_holds(self.entries())

    @staticmethod
    def ticket_holds(entries: tuple[ReviewedShadowEntry, ...]) -> dict[int, int]:
        """Validate exact held ticket/company pairs from already parsed entries."""
        holds: dict[int, int] = {}
        for row in entries:
            context = dict(row.selector_context)
            if "legacy_ticket_hold" not in context:
                continue
            if (context["legacy_ticket_hold"] != "true"
                    or context.get("target_type") != "ticket"):
                raise JsonShadowBoundaryError("REGISTERED_SHADOW_TICKET_HOLD_INVALID")
            ids = (row.selection.target_id, row.selection.client_id)
            if any(not re.fullmatch(r"[1-9][0-9]{0,18}", value)
                   or int(value) > 2**63 - 1 for value in ids):
                raise JsonShadowBoundaryError("REGISTERED_SHADOW_TICKET_HOLD_IDENTITY_INVALID")
            ticket_id, company_id = map(int, ids)
            if ticket_id in holds and holds[ticket_id] != company_id:
                raise JsonShadowBoundaryError("REGISTERED_SHADOW_TICKET_HOLD_CLIENT_CONFLICT")
            holds[ticket_id] = company_id
        return holds

    def select(self, playbook_id: str, target_id: str) -> ReviewedShadowEntry | None:
        return next((row for row in self.entries()
                     if row.selection.playbook_id == playbook_id
                     and row.selection.target_id == target_id), None)


def reviewed_ticket_hold_loader(policy_path: Path | None, *, split_store_path=None,
                                registry_path=None, request_factory=None, orchestrator=None):
    """The same exact holds protect worker, wakes, questions and notification drains."""
    if policy_path is None:
        return None
    policy = ReviewedShadowPolicyFile(policy_path)
    policy.legacy_ticket_holds()

    def load():
        holds = policy.legacy_ticket_holds()
        if not any(row.selection.playbook_id == "vulscan_multi_device_split" for row in policy.entries()):
            return holds
        if any(value is None for value in (split_store_path, registry_path, request_factory, orchestrator)):
            raise JsonShadowBoundaryError("REGISTERED_SPLIT_HOLD_COMPOSITION_REQUIRED")
        from .json_vulscan_worker import RegisteredJsonVulscanSplit
        from .ticket_split_runtime import SQLiteTicketSplitStore
        store = SQLiteTicketSplitStore(Path(split_store_path), read_only=True)
        try:
            adapter = RegisteredJsonVulscanSplit(
                policy=policy, registry_path=registry_path, request_factory=request_factory,
                orchestrator=orchestrator, promotion_store=None, split_store=store)
            children = adapter.resolve_ticket_holds()
            if any(ident in holds and holds[ident] != client for ident, client in children.items()):
                raise JsonShadowBoundaryError("REGISTERED_SPLIT_HOLD_CLIENT_CONFLICT")
            return {**holds, **children}
        finally:
            store.close()

    return load


def read_active_reviewed_document(registry_path: Path, selection: ReviewedShadowSelection):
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
        # Activation and immutable review binding are independent of authority.
        # Each consumer must additionally enforce its own allowed operations.
        return row
    finally:
        store.close()


class RegisteredJsonSelectionGuard:
    """Revalidate an exact policy selection and activation at every port boundary."""

    def __init__(self, *, policy, registry_path, entry, active_row):
        self.policy = policy
        self.registry_path = registry_path
        self.entry = entry
        self.activation_identity = (active_row.activated_by, active_row.activated_at)

    def require_current(self):
        selection = self.entry.selection
        self.policy.legacy_ticket_holds()
        current = self.policy.select(selection.playbook_id, selection.target_id)
        if current != self.entry or not current.enabled:
            raise JsonShadowBoundaryError("REGISTERED_JSON_POLICY_CHANGED")
        active = read_active_reviewed_document(self.registry_path, selection)
        if (active is None or
                (active.activated_by, active.activated_at) != self.activation_identity):
            raise JsonShadowBoundaryError("REGISTERED_JSON_ACTIVATION_CHANGED")
        return active.document


def _read_active(registry_path: Path, selection: ReviewedShadowSelection):
    row = read_active_reviewed_document(registry_path, selection)
    if row is not None:
        _validate_shadow_document(
            row.document, allowed_read_capabilities=selection.allowed_read_capabilities)
    return row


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
