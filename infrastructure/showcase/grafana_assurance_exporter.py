#!/usr/bin/env python3
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from datetime import datetime, timezone
import math
import re
import sqlite3
import os
from pathlib import Path
import time

if __package__:
    from .grafana_telemetry_policy import PANEL_STATES, manifest_digest, telemetry_policy
else:
    from grafana_telemetry_policy import PANEL_STATES, manifest_digest, telemetry_policy

STATE = Path(os.getenv("JASON_GRAFANA_ASSURANCE_STATE", "/var/lib/jason/observability/grafana-assurance.json"))
HOST = os.getenv("JASON_GRAFANA_ASSURANCE_HOST", "0.0.0.0")
PORT = int(os.getenv("JASON_GRAFANA_ASSURANCE_PORT", "9474"))


# This is the actual Ticket Core ledger. Read only the fixed aggregate schema,
# with WAL semantics. Never use the retired legacy DB, immutable=1, raw ticket
# records, caller paths, a writable connection or a new cross-container mount.
WORKER_DB = Path("/var/lib/jason/ticket-core/autonomy-operational-work.sqlite3")
MANIFEST = Path(__file__).absolute().parents[2] / "config/observability/grafana-dashboard-manifest.json"
SCAN_FIELDS = (
    "pages_traversed", "provider_items", "duplicate_items", "evaluated", "eligible",
    "unsupported", "governance_blocked", "assigned_elsewhere", "active_slots",
    "selected", "waiting_device", "human_review",
)
CLASS_STATES = (
    "complete", "eligible_now", "governance_blocked", "not_actionable",
    "unsupported_capability", "waiting_dependency", "waiting_device_access",
    "waiting_recheck", "waiting_human_review", "other",
)


def timestamp(value, now):
    if not isinstance(value, str) or not 10 <= len(value) <= 40:
        raise ValueError("timestamp")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError("timestamp")
    result = parsed.timestamp()
    if not math.isfinite(result) or not 0 < result <= now:
        raise ValueError("timestamp")
    return result


def read_canonical_scan(path: Path, *, max_age: int, now=None):
    if path.is_symlink() or not path.is_file():
        return None
    connection = None
    try:
        connection = sqlite3.connect(path.absolute().as_uri() + "?mode=ro",
                                     uri=True, timeout=0.2)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        scan = connection.execute(
            "SELECT scanned_at," + ",".join(SCAN_FIELDS) +
            " FROM autonomy_ticket_scan_cycle ORDER BY scanned_at DESC LIMIT 1"
        ).fetchone()
        heartbeat = connection.execute(
            "SELECT last_started_at,last_completed_at,state "
            "FROM autonomy_ticket_worker_heartbeat WHERE singleton_id=1"
        ).fetchone()
        if scan is None or heartbeat is None:
            return None
        # Do not disclose any ticket ID, reason code or unknown state label.
        # Only the aggregate of the same completed classification snapshot is
        # usable; the worker commits classifications before its scan row.
        classes = connection.execute(
            "SELECT state,COUNT(*) AS n,MIN(last_seen) AS oldest_observed,"
            "MAX(last_seen) AS newest_observed,COUNT(last_seen) AS observed,"
            "SUM(CASE WHEN selected_count=0 THEN 1 ELSE 0 END) AS never_selected,"
            "SUM(CASE WHEN typeof(selected_count)!='integer' OR selected_count<0 THEN 1 ELSE 0 END) AS invalid_selection,"
            "COUNT(first_seen) AS first_seen_count,MIN(first_seen) AS oldest_first,MAX(first_seen) AS newest_first "
            "FROM autonomy_ticket_classification GROUP BY state"
        ).fetchall()
        current = time.time() if now is None else now
        success = timestamp(scan["scanned_at"], current)
        started = timestamp(heartbeat["last_started_at"], current)
        finished = timestamp(heartbeat["last_completed_at"], current)
        state = heartbeat["state"]
        if (finished < success or state not in ("completed", "failed", "running")
                or (state == "completed" and finished != success)
                or (state in ("completed", "failed") and started > finished)
                or (state == "running" and started < finished)):
            return None
        failed = state == "failed" or finished > success
        counts = {key: scan[key] for key in SCAN_FIELDS}
        if (any(type(v) is not int or v < 0 for v in counts.values())
                or counts["pages_traversed"] == 0
                or not counts["selected"] <= counts["eligible"] <= counts["evaluated"]):
            return None
        fresh = not failed and current - success <= max_age
        result = {"success": success, "finished": finished, "failed": failed,
                  "fresh": fresh, "counts": counts}
        if not fresh:
            return result
        class_counts = dict.fromkeys(CLASS_STATES, 0)
        coherent = bool(classes) or counts["evaluated"] == 0
        never_selected, oldest = 0, None
        for row in classes:
            try:
                if (type(row["n"]) is not int or row["n"] < 0
                        or row["observed"] != row["n"] or row["first_seen_count"] != row["n"]
                        or row["invalid_selection"] != 0
                        or timestamp(row["oldest_first"], current) > success
                        or timestamp(row["newest_first"], current) > success
                        or timestamp(row["oldest_observed"], current) != success
                        or timestamp(row["newest_observed"], current) != success):
                    coherent = False
                    break
                key = row["state"] if row["state"] in CLASS_STATES else "other"
                class_counts[key] += row["n"]
                if key == "eligible_now":
                    never_selected = row["never_selected"]
                    oldest = timestamp(row["oldest_first"], current)
                    if type(never_selected) is not int or not 0 <= never_selected <= row["n"] or oldest > success:
                        coherent = False
                        break
            except (TypeError, ValueError, OverflowError):
                coherent = False
                break
        # The worker records the current classifications from the same
        # candidate population immediately before its scan snapshot. Exact
        # timestamps alone cannot prove the classification population is
        # complete (e.g. a lost/deleted row at that timestamp).
        # These four scan fields are derived from the final class states
        # by both reviewed worker versions. Eligibility is instead measured
        # at admission before work advances, so never compare it to eligible_now.
        exact_categories = {"unsupported": "unsupported_capability",
                            "governance_blocked": "governance_blocked",
                            "waiting_device": "waiting_device_access",
                            "human_review": "waiting_human_review"}
        if (coherent and sum(class_counts.values()) == counts["evaluated"]
                and all(counts[field] == class_counts[state] for field,state in exact_categories.items())):
            result["classes"] = class_counts
            result["never_selected"] = never_selected
            # This is first-seen age of a currently eligible ticket, not
            # elapsed time in the eligible state. Omit age for a verified
            # zero population, not an invented zero age.
            if oldest is not None:
                result["oldest_age"] = current - oldest
        return result
    except (OSError, sqlite3.Error, TypeError, ValueError, OverflowError):
        return None
    finally:
        if connection is not None:
            connection.close()


def canonical_metrics(manifest, *, now=None):
    try:
        policy = telemetry_policy(manifest)
        scan = read_canonical_scan(WORKER_DB, max_age=policy["scan_max_age_seconds"], now=now)
    except (OSError, TypeError, ValueError):
        scan = None
    lines = [
        "# TYPE jason_ticket_core_scan_source_available gauge",
        f"jason_ticket_core_scan_source_available {int(scan is not None)}",
        "# TYPE jason_ticket_core_scan_fresh gauge",
        f"jason_ticket_core_scan_fresh {int(scan is not None and scan['fresh'])}",
        "# TYPE jason_ticket_core_classification_available gauge",
        f"jason_ticket_core_classification_available {int(scan is not None and 'classes' in scan)}",
    ]
    if scan is None:
        return lines
    lines += [
        "# TYPE jason_ticket_core_last_success_timestamp_seconds gauge",
        f"jason_ticket_core_last_success_timestamp_seconds {scan['success']:.6f}",
        "# TYPE jason_ticket_core_last_finished_attempt_timestamp_seconds gauge",
        f"jason_ticket_core_last_finished_attempt_timestamp_seconds {scan['finished']:.6f}",
        "# TYPE jason_ticket_core_failure_since_success gauge",
        f"jason_ticket_core_failure_since_success {int(scan['failed'])}",
    ]
    if not scan["fresh"]:
        return lines
    lines.append("# TYPE jason_ticket_core_scan gauge")
    lines.extend(f'jason_ticket_core_scan{{metric="{k}"}} {v}' for k, v in scan["counts"].items())
    if "classes" in scan:
        lines.append("# TYPE jason_ticket_core_classification gauge")
        lines.extend(f'jason_ticket_core_classification{{state="{k}"}} {v}' for k, v in scan["classes"].items())
        lines += ["# TYPE jason_ticket_core_eligible_never_selected gauge",
                  f"jason_ticket_core_eligible_never_selected {scan['never_selected']}"]
        if "oldest_age" in scan:
            lines += ["# HELP jason_ticket_core_oldest_eligible_age_seconds Age since first seen of the oldest currently eligible ticket.",
                      "# TYPE jason_ticket_core_oldest_eligible_age_seconds gauge",
                      f"jason_ticket_core_oldest_eligible_age_seconds {scan['oldest_age']:.0f}"]
    return lines


def coverage_metrics(data, manifest, *, now=None, expected_revision=None):
    try:
        policy = telemetry_policy(manifest)
        current = time.time() if now is None else now
        coverage = data["panel_coverage"]
        checked = timestamp(coverage["checked_at"], current)
        declared = [row["uid"] for row in manifest["dashboards"]]
        rows = coverage["dashboards"]
        valid = (current - checked <= policy["report_max_age_seconds"]
                 and coverage["scope"] == "source_instant_query_advisory"
                 and type(rows) is dict and len(declared) == len(set(declared))
                 and set(rows) == set(declared) and len(rows) <= 64
                 and all(isinstance(uid, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", uid)
                         and type(counts) is dict and set(counts) == set(PANEL_STATES)
                         and all(type(v) is int and 0 <= v <= 1024 for v in counts.values())
                         and sum(counts.values()) <= 1024
                         for uid, counts in rows.items())
                 and coverage["source_revision"] == data["source_revision"]
                 and (expected_revision is None or coverage["source_revision"] == expected_revision)
                 and coverage["manifest_sha256"] == manifest_digest(manifest))
        if not valid:
            raise ValueError("coverage")
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return ["# TYPE jason_grafana_panel_coverage_available gauge",
                "jason_grafana_panel_coverage_available 0"]
    lines = ["# TYPE jason_grafana_panel_coverage_available gauge",
             "jason_grafana_panel_coverage_available 1",
             "# TYPE jason_grafana_panel_coverage_timestamp_seconds gauge",
             f"jason_grafana_panel_coverage_timestamp_seconds {checked:.6f}",
             "# TYPE jason_grafana_panel_targets gauge"]
    for uid, counts in sorted(rows.items()):
        lines.extend(f'jason_grafana_panel_targets{{dashboard="{uid}",outcome="{state}"}} {n}'
                     for state, n in sorted(counts.items()))
    return lines


def esc(value: object) -> str:
    return str(value).replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n')


def render() -> str:
    data = {}
    try:
        data = json.loads(STATE.read_text(encoding="utf-8"))
        status = str(data.get("status", "NOT_PROVEN"))
        summary = data.get("summary", {}) if isinstance(data.get("summary"), dict) else {}
        ts = STATE.stat().st_mtime
        revision = str(data.get("source_revision", "unknown"))
    except Exception:
        status, summary, ts, revision = "NOT_PROVEN", {}, 0.0, "unknown"
    lines = [
        "# HELP jason_grafana_configuration_assurance Whether Grafana configuration assurance currently passes.",
        "# TYPE jason_grafana_configuration_assurance gauge",
        f"jason_grafana_configuration_assurance {1 if status == 'PASS' else 0}",
        "# HELP jason_grafana_configuration_drift Whether deterministic Grafana configuration drift is present.",
        "# TYPE jason_grafana_configuration_drift gauge",
        f"jason_grafana_configuration_drift {1 if status == 'DRIFTED' else 0}",
        "# HELP jason_grafana_configuration_not_proven Whether Grafana assurance lacks sufficient evidence.",
        "# TYPE jason_grafana_configuration_not_proven gauge",
        f"jason_grafana_configuration_not_proven {1 if status == 'NOT_PROVEN' else 0}",
        "# HELP jason_grafana_assurance_timestamp_seconds Timestamp of the latest Grafana assurance report.",
        "# TYPE jason_grafana_assurance_timestamp_seconds gauge",
        f"jason_grafana_assurance_timestamp_seconds {ts:.0f}",
        "# HELP jason_grafana_required_dashboards Number of repository-declared required Grafana dashboards.",
        "# TYPE jason_grafana_required_dashboards gauge",
        f"jason_grafana_required_dashboards {int(summary.get('required_dashboards', 0) or 0)}",
        "# HELP jason_grafana_dashboard_inventory_pass Number of required dashboards verified through Grafana API.",
        "# TYPE jason_grafana_dashboard_inventory_pass gauge",
        f"jason_grafana_dashboard_inventory_pass {int(summary.get('grafana_dashboards_pass', 0) or 0)}",
        "# HELP jason_grafana_dashboard_source_files_pass Number of required dashboard source files matching declared hashes.",
        "# TYPE jason_grafana_dashboard_source_files_pass gauge",
        f"jason_grafana_dashboard_source_files_pass {int(summary.get('source_files_pass', 0) or 0)}",
        "# HELP jason_grafana_metric_dependencies_pass Number of declared dashboard metric dependencies currently satisfied.",
        "# TYPE jason_grafana_metric_dependencies_pass gauge",
        f"jason_grafana_metric_dependencies_pass {int(summary.get('metric_dependencies_pass', 0) or 0)}",
        "# HELP jason_observability_release_info Immutable observability release currently checked.",
        "# TYPE jason_observability_release_info gauge",
        f'jason_observability_release_info{{source_revision="{esc(revision)}"}} 1',
    ]
    try:
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        manifest = {}
    lines.extend(canonical_metrics(manifest))
    revision = MANIFEST.resolve().parents[2].name
    lines.extend(coverage_metrics(data, manifest, expected_revision=revision
                                  if re.fullmatch(r"[a-f0-9]{40}", revision) else None))
    return "\n".join(lines) + "\n"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/metrics":
            body = render().encode()
            self.send_response(200); self.send_header("Content-Type", "text/plain; version=0.0.4"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
        elif self.path == "/health":
            body = b"ok\n"; self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
        else:
            self.send_response(404); self.end_headers()
    def log_message(self, *_args):
        return


if __name__ == "__main__":
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
