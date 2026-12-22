"""Offline, deterministic source projection for independent verifier review.

The original bootstrap cannot review this transition. A separately admitted
prior generation must verify history itself at inspection AND recovery. Build
its source as data only, with no dependency on the proposed successor at run
time. This module cannot install, select, sign, enroll or authorize anything.
"""
from hashlib import sha256
import json

from tools.owner_objective_current_scope import (
    ANCHOR_ENTRY, ANCHOR_FILES, ANCHOR_SUCCESSOR_IMPLEMENTATION, anchor_source_declarations,
)

BASE = "44b4e954626283db4ae31b5ef6f29d62a09d292b"
HISTORY = "e5c198dd89de516f07fa6c67a10fcb42ddc5f9db"
INSTALL = "tools/owner_objective_current_install.py"
WORKER = "tools/owner_objective_root_worker.py"
SUCCESSOR = ANCHOR_SUCCESSOR_IMPLEMENTATION
BASE_MAP = "16e86043bef34446269e25089dd174caab8a16df2b0c860ea3ece79b975ecc3b"
HISTORY_MAP = "818b58a984570691cec22969aacdbec12cce9698cbb2ac823d0f639c874ce158"
VERIFIER_MAP = "610fd0ab37b5a85ecd56dd9d05ba07177215baeb8e4f4050d09b07abcc805448"


def source_digest(files):
    pins = {name: sha256(raw).hexdigest() for name, raw in files.items()}
    return sha256(json.dumps(pins, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _require(ok):
    if not ok:
        raise PermissionError("PRIOR_VERIFIER_SOURCE_MISMATCH")


def _section(raw, start, end):
    _require(raw.count(start) == 1)
    tail = raw[raw.index(start):]
    _require(end in tail)
    return tail[:tail.index(end)]


def project(read_blob):
    """Read immutable Git objects, never working-tree or installed module imports."""
    entry = read_blob(BASE, ANCHOR_ENTRY)
    actions, names = anchor_source_declarations(entry, ANCHOR_FILES)
    prior = {name: read_blob(BASE, name) for name in names}
    history = {name: read_blob(HISTORY, name) for name in names}
    _require(prior[ANCHOR_ENTRY] == entry and source_digest(prior) == BASE_MAP
             and source_digest(history) == HISTORY_MAP)
    result = prior.copy()

    # Take only the fixed private receipt reader. No new controller dispatch.
    end = b"def load_verified("
    reader = _section(history[WORKER], b"# Historical evidence only.", end)
    result[WORKER] = prior[WORKER].replace(end, reader + end, 1)

    # Preserve the old registration policy and ordinary refresh. Only the
    # independent successor inherits the sealed observation implementation.
    start = b"    def native_observation(self):\n        own="
    stop = b"    def inspect_for_teams("
    before = _section(prior[INSTALL], start, stop)
    after = _section(history[INSTALL], b"    def native_observation(self):\n        return self._observe_native(", stop)
    probe = _section(history[INSTALL], b"_MAINTENANCE_PROBE = ", b"_INITIAL_SNAPSHOT = ")
    result[INSTALL] = prior[INSTALL].replace(before, after, 1).replace(
        b"_INITIAL_SNAPSHOT = ", probe + b"_INITIAL_SNAPSHOT = ", 1)
    result[SUCCESSOR] = history[SUCCESSOR]
    _require(result[SUCCESSOR] == prior[SUCCESSOR].replace(
        b"AnchorSuccessorHost(install.RefreshHost)", b"AnchorSuccessorHost(install.MaintenanceRefreshHost)", 1))
    _require({n for n in names if prior[n] != result[n]} == {INSTALL, WORKER, SUCCESSOR})
    _require(anchor_source_declarations(result[ANCHOR_ENTRY], ANCHOR_FILES) == (actions, names))
    _require(source_digest(result) == VERIFIER_MAP)
    return result
