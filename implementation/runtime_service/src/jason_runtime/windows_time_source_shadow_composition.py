"""Compose the read-only Windows time-source shadow maintenance service."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from autonomous_remediation.autonomous_principal import AutonomousPrincipal, AutonomousRequestFactory
from autonomous_remediation.playbook_autonomy_approval import SQLitePlaybookAutonomyApprovalStore

from .autonomy_shadow_runtime import GovernedAutonomyReadPort
from .windows_time_source_shadow import (
    SQLiteWindowsTimeSourceShadowState,
    WindowsTimeSourceShadowMaintenance,
)


def build_windows_time_source_shadow_maintenance(
    *,
    enabled: bool,
    identity_authority,
    capabilities,
    approvals,
    execution_ledger,
    orchestrator,
    state_db: Path,
    promotion_db: Path,
    cadence_minutes: int = 15,
    audit=None,
    registered_classifier=None,
    registered_policy_path: Path | None = None,
    registered_registry_path: Path | None = None,
    registered_state_db: Path | None = None,
):
    if not enabled:
        return None

    promotion_store = SQLitePlaybookAutonomyApprovalStore(promotion_db)
    request_factory = AutonomousRequestFactory(
        principal=AutonomousPrincipal(),
        authority=identity_authority,
        capabilities=capabilities,
        approvals=approvals,
        execution_ledger=execution_ledger,
        promotion_store=promotion_store,
    )
    if registered_policy_path is not None:
        from .json_registered_shadow import RegisteredJsonShadowRuntime, ReviewedShadowPolicyFile
        from .json_windows_time_sweep import RegisteredWindowsTimeClassifier, reviewed_time_scope_from_policy
        if registered_classifier is not None or registered_registry_path is None or registered_state_db is None:
            raise ValueError("REGISTERED_SHADOW_COMPOSITION_CONFLICT")
        policy = ReviewedShadowPolicyFile(registered_policy_path)
        # Reject invalid configuration when composing; subsequent reads reload
        # the exact file. No registry writes or authority changes.
        policy.entries()
        from datetime import datetime, timezone
        runtime = RegisteredJsonShadowRuntime(
            registry_path=registered_registry_path, state_path=registered_state_db,
            request_factory=request_factory, orchestrator=orchestrator,
            clock=lambda: datetime.now(timezone.utc))
        registered_classifier = RegisteredWindowsTimeClassifier(
            runtime=runtime,
            selection_for_alert=lambda uid: reviewed_time_scope_from_policy(policy, uid),
            audit=audit,
        )
    reads = GovernedAutonomyReadPort(
        request_factory=request_factory,
        orchestrator=orchestrator,
        policy_id="windows-time-source-shadow-read-v1",
    )
    return WindowsTimeSourceShadowMaintenance(
        reads=reads,
        state=SQLiteWindowsTimeSourceShadowState(state_db),
        cadence=timedelta(minutes=int(cadence_minutes)),
        audit=audit,
        registered_classifier=registered_classifier,
    )
