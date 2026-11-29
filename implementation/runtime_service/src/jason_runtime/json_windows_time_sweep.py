"""Isolated source-only Windows Time JSON classifier on the legacy cadence.

Reuses existing legacy SQLiteWindowsTimeSourceShadowState and its deterministic
alert filtering, and the new JSON reader/projection. This is NOT installed as a
new production scheduler or dispatch path. Its role is per-playbook synthetic
legacy-vs-JSON sweep acceptance prior to an approved cutover.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Mapping

from autonomous_remediation.json_shadow_integration import JsonShadowBoundaryError
from .windows_time_source_shadow import (
    SQLiteWindowsTimeSourceShadowState, _alert_items, is_time_source_alert,
)
from .json_registered_shadow import RegisteredJsonShadowRuntime, ReviewedShadowSelection
from .json_windows_time_preprod import (
    build_windows_time_json_readonly_preprod, PLAYBOOK_ID, READ_CAPABILITIES,
)
from .json_windows_time_projection import (
    project_windows_time_json_decision, windows_time_decision_from_json,
)
from .json_windows_time_facts import reduce_windows_time_shadow


class WindowsTimeJsonIsolatedSweep:
    def __init__(
        self, *,
        isolated_root: Path,
        client_id: str,
        verified_site: str,
        request_factory: Any,
        orchestrator: Any,
        state: SQLiteWindowsTimeSourceShadowState,
        clock,
        cadence: timedelta = timedelta(minutes=15),
        max_alerts_per_sweep: int = 40,
        audit=None,
    ) -> None:
        if cadence < timedelta(minutes=1):
            raise ValueError("TIME_SOURCE_CADENCE_TOO_SHORT")
        if not 1 <= max_alerts_per_sweep <= 100:
            raise ValueError("TIME_SOURCE_ALERT_LIMIT_INVALID")
        if not client_id.strip() or not verified_site.strip():
            raise JsonShadowBoundaryError("TIME_SOURCE_TRUSTED_SITE_SCOPE_MISSING")
        self.root = Path(isolated_root)
        self.client_id = client_id
        self.verified_site = verified_site
        self.request_factory = request_factory
        self.orchestrator = orchestrator
        self.state = state
        self.clock = clock
        self.cadence = cadence
        self.max_alerts = max_alerts_per_sweep
        self.audit = audit

    def tick(self) -> bool:
        now = self.clock()
        last = self.state.last_run_at()
        if last is not None and now - last < self.cadence:
            return False
        self.run_once(now=now)
        return True

    def run_once(self, *, now: datetime) -> Mapping[str, int]:
        """One bounded synthetic shadow sweep, never a production dispatcher."""
        if not isinstance(now, datetime) or now.tzinfo is None:
            raise JsonShadowBoundaryError("TIME_SOURCE_SWEEP_CLOCK_REQUIRED")
        from .autonomy_shadow_runtime import GovernedAutonomyReadPort
        reads = GovernedAutonomyReadPort(
            request_factory=self.request_factory,
            orchestrator=self.orchestrator,
            client_id=self.client_id,
            policy_id="json-migration-readonly-preprod-v1",
        )
        response = reads.execute("management.alert.search", {"status": "open"})
        summary = {
            "open_seen": 0, "matched": 0, "identified": 0,
            "recurring": 0, "waiting_device_access": 0,
            "inconclusive": 0, "changed": 0, "mutations": 0,
        }
        if response.get("status") != "succeeded":
            summary["inconclusive"] = 1
            self.state.mark_run(now)
            return summary
        alerts = _alert_items(response)
        summary["open_seen"] = len(alerts)
        matches = [alert for alert in alerts if is_time_source_alert(alert)]
        # A larger provider page must not be truncated silently: require an
        # explicit bounded recovery strategy and do not mutate or claim
        # successful completion when the batch exceeds the approved limit.
        if len(matches) > self.max_alerts:
            raise JsonShadowBoundaryError("TIME_SOURCE_ALERT_BATCH_LIMIT")
        seen: set[str] = set()
        for alert in matches:
            summary["matched"] += 1
            alert_uid = str(alert.get("alertUid") or "").strip()
            if not alert_uid or alert_uid in seen:
                summary["inconclusive"] += 1
                continue
            seen.add(alert_uid)
            source = alert.get("alertSourceInfo")
            if not isinstance(source, Mapping) or (
                str(source.get("siteName") or "").strip().casefold()
                != self.verified_site.casefold()
            ):
                summary["inconclusive"] += 1
                continue
            runner = build_windows_time_json_readonly_preprod(
                enabled=True,
                isolated_root=self.root,
                client_id=self.client_id,
                client_site_binding=self.verified_site,
                request_factory=self.request_factory,
                orchestrator=self.orchestrator,
                clock=lambda: now,
            )
            try:
                result = runner.run(
                    run_id=f"time-source-json:{alert_uid}:{now.isoformat()}",
                    client_id=self.client_id,
                    target_id=alert_uid,
                    trusted_seed={
                        "client_id": self.client_id, "target_id": alert_uid,
                    },
                )
                changed = project_windows_time_json_decision(
                    result=result, state=self.state, at=now,
                    audit=self.audit,
                )
                if changed is None:
                    summary["inconclusive"] += 1
                    continue
                summary["identified"] += 1
                if result.facts["classification"] == "RECURRING_FAILURE":
                    summary["recurring"] += 1
                if result.facts["classification"] == "WAITING_DEVICE_ACCESS":
                    summary["waiting_device_access"] += 1
                if changed:
                    summary["changed"] += 1
            finally:
                runner.state.close()
        self.state.mark_run(now)
        return summary


# Source integration into the existing Windows Time maintenance worker.
# No parallel scheduler, registry write, provider grant or production enablement.
@dataclass(frozen=True)
class ReviewedTimeSourceScope:
    """Independently reviewed target/selector facts, never alert-derived scope."""
    selection: ReviewedShadowSelection
    site_name: str
    device_uid: str
    hostname: str
    enabled: bool = True

    def __post_init__(self):
        if (type(self.selection) is not ReviewedShadowSelection
                or type(self.enabled) is not bool
                or self.selection.playbook_id != PLAYBOOK_ID
                or self.selection.allowed_read_capabilities != READ_CAPABILITIES
                or not all(isinstance(x, str) and x and x.strip() == x for x in (
                    self.site_name, self.device_uid, self.hostname))):
            raise JsonShadowBoundaryError("TIME_SOURCE_REVIEWED_SCOPE_INVALID")


def reviewed_time_scope_from_policy(policy, alert_uid: str) -> ReviewedTimeSourceScope | None:
    entry = policy.select(PLAYBOOK_ID, alert_uid)
    if entry is None:
        return None
    context = dict(entry.selector_context)
    if set(context) != {"site_name", "device_uid", "hostname"}:
        raise JsonShadowBoundaryError("TIME_SOURCE_REVIEWED_CONTEXT_INVALID")
    return ReviewedTimeSourceScope(entry.selection, context["site_name"],
                                   context["device_uid"], context["hostname"], entry.enabled)


class RegisteredWindowsTimeClassifier:
    """Select exact reviewed JSON targets within the existing cadence worker.

    The trusted configuration reader supplies a fresh scope for an alert UID.
    None explicitly selects ordinary legacy processing for an unrelated alert.
    Once selected, all failure/retirement conditions remain inconclusive.
    """

    def __init__(self, *, runtime: RegisteredJsonShadowRuntime, selection_for_alert, audit=None):
        if not callable(selection_for_alert):
            raise JsonShadowBoundaryError("TIME_SOURCE_REVIEWED_SCOPE_READER_REQUIRED")
        self.runtime = runtime
        self.selection_for_alert = selection_for_alert
        self.audit = audit

    def classify(self, alert: Mapping[str, Any], *, now: datetime):
        uid = str(alert.get("alertUid") or "").strip()
        try:
            scope = self.selection_for_alert(uid)
            if scope is None:
                return False, None
            if type(scope) is not ReviewedTimeSourceScope or scope.selection.target_id != uid:
                raise JsonShadowBoundaryError("TIME_SOURCE_REVIEWED_TARGET_CHANGED")
            if scope.enabled is False:
                return True, None
            source = alert.get("alertSourceInfo")
            if not isinstance(source, Mapping) or (
                str(source.get("siteName") or "").casefold() != scope.site_name.casefold()
                or str(source.get("deviceUid") or "") != scope.device_uid
                or str(source.get("deviceName") or "").casefold() != scope.hostname.casefold()
            ):
                raise JsonShadowBoundaryError("TIME_SOURCE_REVIEWED_IDENTITY_CHANGED")
            selectors = {
                "management.alert.search": {"status": "open"},
                "endpoint.device.read": {"resource_id": scope.device_uid},
                "endpoint.alert.history.search": {"resource_id": scope.device_uid},
            }
            result = self.runtime.run(
                enabled=True, selection=scope.selection,
                run_id=f"time-source-json:{uid}:{now.isoformat()}",
                normalize=lambda cap, res, facts: reduce_windows_time_shadow(
                    cap, res, facts, at=now, expected_site=scope.site_name),
                verify_selector=lambda sel, cap, args: (
                    sel == scope.selection and cap in selectors and args == selectors[cap]
                    and self.selection_for_alert(uid) == scope),
            )
            if self.selection_for_alert(uid) != scope:
                raise JsonShadowBoundaryError("TIME_SOURCE_REVIEWED_POLICY_CHANGED")
            if result is None:
                return True, None
            decision = windows_time_decision_from_json(result)
            if decision is not None and (
                decision.alert_uid != uid or decision.device_uid != scope.device_uid
                or decision.hostname.casefold() != scope.hostname.casefold()
                or decision.site.casefold() != scope.site_name.casefold()
            ):
                raise JsonShadowBoundaryError("TIME_SOURCE_VERIFIED_RESULT_SCOPE_CHANGED")
            return True, decision
        except (JsonShadowBoundaryError, RuntimeError, OSError, ValueError, KeyError) as exc:
            if self.audit is not None:
                self.audit.record("autonomy.windows_time_registered_shadow_denied", {
                    "alert_uid": uid, "reason": type(exc).__name__, "mutated": False,
                })
            return True, None
