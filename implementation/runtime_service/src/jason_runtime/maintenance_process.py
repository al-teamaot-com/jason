from __future__ import annotations

from contextlib import nullcontext
from dataclasses import replace
import logging
import time

from .composition import RuntimeSettings, build_runtime_application
from .ticket_worker_ownership import exclusive_ticket_worker_owner


logger = logging.getLogger(__name__)


def autonomy_maintenance_enabled(settings: RuntimeSettings) -> bool:
    return bool(
        settings.autonomy_worker_enabled
        or settings.autonomy_shadow_enabled
        or settings.autonomy_review_enabled
        or settings.support_repair_autonomy_enabled
        or (settings.universal_approval_mode == "enforced" and settings.universal_approval_worker_enabled)
        or (settings.owner_uat_mode == "nonexecuting_test_only" and settings.owner_uat_worker_enabled)
    )


def http_runtime_settings(settings: RuntimeSettings) -> RuntimeSettings:
    """Return settings for the request-serving process with autonomy maintenance disabled."""

    return replace(
        settings,
        autonomy_worker_enabled=False,
        autonomy_shadow_enabled=False,
        # Keep the Teams response endpoint while disabling duplicate card
        # generation: HTTP and maintenance use the same durable ledger.
        playbook_approval_ingress_enabled=(
            settings.autonomy_review_enabled or settings.playbook_approval_ingress_enabled
        ),
        autonomy_review_enabled=False,
        support_repair_autonomy_enabled=False,
        universal_approval_worker_enabled=False,
        release_mobile_approval_worker_enabled=False,
        owner_uat_worker_enabled=False,
    )


def ticket_worker_runtime_settings(settings: RuntimeSettings) -> RuntimeSettings:
    """Ticket process owns one ticket-admission ledger and no auxiliary loops."""
    # Stage C external and embedded dispatch children own ONLY the operational
    # ticket-worker loop. Do not inherit unrelated HTTP/Teams approval flows,
    # non-ticket schedulers or PM-related background services from the parent.
    # Preserve worker provider and promotion flags, but never paid AI routing.
    return replace(
        settings,
        autonomy_worker_enabled=True,
        autonomy_shadow_enabled=False,
        autonomy_review_enabled=False,
        playbook_approval_ingress_enabled=False,
        support_repair_autonomy_enabled=False,
        universal_approval_mode="off",
        universal_approval_worker_enabled=False,
        release_mobile_approval_mode="off",
        release_mobile_approval_worker_enabled=False,
        owner_uat_mode="off",
        owner_uat_worker_enabled=False,
        drmm_recent_alert_reconciliation_enabled=False,
        windows_time_source_shadow_enabled=False,
        # Neither legacy hosted flag represents a subscription route.
        hosted_semantics_enabled=False,
        hosted_conversation_enabled=False,
        dynamic_conversation_enabled=False,
        conversation_experience_enabled=False,
    )


def auxiliary_maintenance_runtime_settings(settings: RuntimeSettings) -> RuntimeSettings:
    """Avoid duplicate ticket admission in the auxiliary maintenance process."""
    return replace(settings, autonomy_worker_enabled=False)


def run_autonomy_maintenance_process(
    settings: RuntimeSettings,
    *,
    idle_sleep_seconds: float = 0.5,
    maintenance_profile: str = "all",
) -> None:
    """Own autonomy maintenance in a separate process with fresh SQLite connections."""

    # The actual provider-dispatch process owns the flock for its *entire*
    # lifetime. A parent-only lock is unsafe: an orphaned dispatch child can
    # continue after its supervisor dies while a replacement takes that lock.
    # Both embedded and external modes use the identical ledger/inode here.
    ownership = (
        exclusive_ticket_worker_owner(settings.autonomy_worker_db)
        if maintenance_profile == "ticket_worker" else nullcontext()
    )
    with ownership:
        application = (
            build_runtime_application(settings) if maintenance_profile == "all"
            else build_runtime_application(settings, maintenance_profile=maintenance_profile)
        )
        maintenance = application.maintenance
        if maintenance is None:
            return
        readback = None
        if maintenance_profile == "ticket_worker":
            from .ticket_worker_readback import TicketWorkerReadbackPublisher
            readback = TicketWorkerReadbackPublisher(maintenance=maintenance, settings=settings)
            readback.publish(force=True)
        while True:
            failed = False
            try:
                maintenance.tick()
            except Exception:
                failed = True
                # Match existing bounded retry behavior; the owner lock is
                # retained across any recoverable maintenance tick failure.
                logger.exception("Autonomy maintenance cycle failed; retrying on next tick")
            if readback is not None:
                readback.publish(tick_failed=failed)
            time.sleep(max(0.05, float(idle_sleep_seconds)))
