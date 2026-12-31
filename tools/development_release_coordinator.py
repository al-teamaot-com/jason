#!/usr/bin/env python3
"""Evidence-only Project Jason development and release coordinator.

The coordinator derives a control-board view from authoritative repository,
roadmap, support, and production-alignment evidence. It recommends work but
never grants deployment or provider authority.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config" / "development-release-coordinator.json"
ROADMAP_STATUS = ROOT / "docs" / "roadmaps" / "Jason-Roadmap-Status.json"
TODO_BACKLOG = ROOT / "docs" / "roadmaps" / "Project-Jason-TODO-and-Future-Ideas.md"
SUPPORT = ROOT / "SUPPORT.md"
AUTOMATED_CHANGE_STATE = ROOT / "docs" / "control" / "AUTOMATED-CHANGE-STATE.json"
RELEASE_MANAGER_STATE_ROOT = Path(
    os.environ.get(
        "JASON_RELEASE_MANAGER_STATE_ROOT",
        "/var/lib/jason/openclaw/release-manager",
    )
)

DEVELOPMENT_STATE = Path(os.environ.get(
    "JASON_DEVELOPMENT_STATE_PATH",
    "/var/lib/jason/openclaw/support-repair/development-state.json",
))

SENSITIVE_PREFIXES = (
    ".github/workflows/",
    "implementation/",
    "infrastructure/",
    "deploy/",
    "config/",
    "scripts/",
    "tools/",
)
SENSITIVE_ROOTS = {"CONTRIBUTING.md", ".github/pull_request_template.md"}

SUPPORT_ROW = re.compile(
    r"^\|\s*(SUPPORT-[^|]+?)\s*\|\s*(P\d)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|"
)
TODO_HEADING = re.compile(r"^###\s+(TODO-[A-Z]+-\d+)\s+—\s+(.+?)\s*$")
FIELD = re.compile(r"^- \*\*(Priority|Status):\*\*\s*(.+?)\s*$")


@dataclass
class Api:
    repository: str
    token: str

    def request(self, path: str, method: str = "GET", payload: dict[str, Any] | None = None) -> Any:
        url = f"https://api.github.com/repos/{self.repository}{path}"
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "project-jason-development-release-coordinator",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))

    def paged(self, path: str, *, key: str | None = None) -> list[dict[str, Any]]:
        page = 1
        results: list[dict[str, Any]] = []
        total = None
        while True:
            sep = "&" if "?" in path else "?"
            payload = self.request(f"{path}{sep}per_page=100&page={page}")
            if key is not None:
                # Check runs are wrapped in an object. Never certify a partial response.
                count = payload.get("total_count") if isinstance(payload, dict) else None
                if type(count) is not int or count < 0 or (total is not None and total != count):
                    raise RuntimeError(f"Invalid or changing total for {path}")
                total = count
                payload = payload.get(key)
            if not isinstance(payload, list):
                raise RuntimeError(f"Expected list response from {path}")
            results.extend(payload)
            if len(payload) < 100 or (total is not None and len(results) >= total):
                if total is not None and (len(results) != total or len({r["id"] for r in results}) != total):
                    raise RuntimeError(f"Incomplete or overlapping pages from {path}")
                return results
            page += 1


def sensitive(path: str) -> bool:
    return path in SENSITIVE_ROOTS or path.startswith(SENSITIVE_PREFIXES)


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def production_health_view(
    production: dict[str, Any],
    *,
    max_age_minutes: int,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Return a fail-closed board view of persisted production-health evidence."""
    view = dict(production or {})
    observed = str(view.get("observed_at") or "")
    status = str(view.get("status") or "")
    if status != "aligned_and_healthy":
        return view
    if not observed:
        view["status"] = "revalidation_required"
        view["freshness"] = "missing_timestamp"
        return view
    try:
        observed_at = datetime.fromisoformat(observed.replace("Z", "+00:00"))
    except ValueError:
        view["status"] = "revalidation_required"
        view["freshness"] = "invalid_timestamp"
        return view
    now = now or datetime.now(timezone.utc)
    if observed_at.tzinfo is None:
        view["status"] = "revalidation_required"
        view["freshness"] = "invalid_timezone"
        return view
    if observed_at > now + timedelta(minutes=2):
        view["status"] = "revalidation_required"
        view["freshness"] = "future_timestamp"
        return view
    age_minutes = max(0.0, (now - observed_at).total_seconds() / 60.0)
    view["evidence_age_minutes"] = round(age_minutes, 1)
    if age_minutes > max_age_minutes:
        view["status"] = "revalidation_required"
        view["freshness"] = "stale"
    else:
        view["freshness"] = "fresh"
    return view


def development_admission_view(
    path: Path | None = None,
    *,
    max_age_minutes: int = 30,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Read-only host claim projection, never an engineering/approval grant.

    A GitHub Actions runner has no live host file; absence is *unknown*, not
    evidence that no conflicts or blocked work exist. No database is accessed.
    """
    path = path or DEVELOPMENT_STATE
    now = now or datetime.now(timezone.utc)
    unknown = {"status": "not_verified", "reason": "host_claim_evidence_unavailable"}
    try:
        info = path.stat()
        if info.st_size <= 0 or info.st_size > 8_000_000:
            return {**unknown, "reason": "host_claim_evidence_size_invalid"}
        state = load_json(path)
        claim = state.get("dependency_admission")
        if not isinstance(claim, dict) or claim.get("schema_version") != "1.0":
            return {**unknown, "reason": "host_claim_schema_unavailable"}
        observed = datetime.fromisoformat(str(claim["observed_at"]).replace("Z", "+00:00"))
        age = (now - observed).total_seconds()
        if observed.tzinfo is None or not -120 <= age <= max_age_minutes * 60:
            return {**unknown, "reason": "host_claim_evidence_stale_or_future"}
        active = claim["active_claims"]
        unclassified = claim["unclassified_active"]
        holds = claim["active_editor_holds"]
        queued = claim["queue"]
        if (not isinstance(active, list) or not isinstance(unclassified, list)
                or not isinstance(holds, dict) or not isinstance(queued, dict)):
            return {**unknown, "reason": "host_claim_inventory_invalid"}
        def identity(v: Any) -> bool:
            return isinstance(v, str) and re.fullmatch(r"DEV-[0-9]{1,9}", v) is not None
        if (not all(map(identity, active + unclassified))
                or not all(map(identity, holds))
                or not all(map(identity, queued))
                or any(not isinstance(v, list) or not all(isinstance(i, dict) and identity(i.get("with"))
                        for i in v) for v in holds.values())
                or any(not isinstance(v, dict) or v.get("state") not in
                    ("queued", "blocked", "blocked_by_dependency") for v in queued.values())):
            return {**unknown, "reason": "host_claim_content_invalid"}
        return {
            "status": "read_only_verified_snapshot",
            "observed_at": observed.isoformat(),
            "active": sorted(set(active)),
            "unclassified": sorted(set(unclassified)),
            "editor_holds": {k: sorted(set(str(i["with"]) for i in v)) for k,v in holds.items()},
            "queued_holds": {k: str(v["state"]) for k,v in queued.items()},
            "production_authority": False,
        }
    except (OSError, ValueError, KeyError, TypeError, AttributeError, json.JSONDecodeError):
        return unknown


def release_control_view(state_root: Path | None = None) -> dict[str, Any]:
    root = state_root or RELEASE_MANAGER_STATE_ROOT
    control_path = root / "production-control-state.json"
    control: dict[str, Any] = {}
    if control_path.is_file():
        try:
            control = load_json(control_path)
        except PermissionError:
            # Normal documentation publication runs as unprivileged al.
            # Its canonical root-owned control file is deliberately 0600.
            # Use only the existing root-published, read-only user snapshot;
            # it conveys evidence but never grants release authority.
            try:
                control = load_json(root / "protected-readback" / control_path.name)
                if control.get("schema_version") != "1.0":
                    raise ValueError("invalid protected control snapshot")
            except (OSError, ValueError, KeyError, TypeError):
                control = {"circuit_breaker": {"state": "unknown", "reason": "unreadable_control_snapshot"}}
        except Exception:
            control = {"circuit_breaker": {"state": "unknown", "reason": "unreadable_control_state"}}

    lock_owner: dict[str, Any] | None = None
    lock_path = root / "production-transaction.lock"
    if lock_path.is_file():
        text_value = lock_path.read_text(encoding="utf-8").strip()
        if text_value:
            try:
                lock_owner = json.loads(text_value)
            except json.JSONDecodeError:
                lock_owner = {"unparsed": text_value[:500]}

    active: list[str] = []
    queued: list[str] = []
    latest_complete_manifest: dict[str, Any] | None = None
    records = root / "records"
    if records.is_dir():
        for path in sorted(records.glob("release-*.json"), key=lambda value: value.stat().st_mtime):
            try:
                record = load_json(path)
            except Exception:
                continue
            state = str(record.get("state") or "")
            release_id = str(record.get("release_id") or path.stem)
            if state == "production":
                active.append(release_id)
            if state == "production_eligible":
                queued.append(release_id)
            manifest = dict((record.get("production") or {}).get("production_manifest") or {})
            if manifest.get("complete") is True:
                latest_complete_manifest = manifest

    breaker = dict(control.get("circuit_breaker") or {})
    drift: dict[str, Any] = {}
    drift_path = root / "production-drift.json"
    if drift_path.is_file():
        try:
            drift = load_json(drift_path)
        except PermissionError:
            try:
                drift = load_json(root / "protected-readback" / drift_path.name)
                if drift.get("schema_version") != "1.0":
                    raise ValueError("invalid protected drift snapshot")
            except (OSError, ValueError, KeyError, TypeError):
                drift = {"status": "unknown", "problems": [{"kind": "unreadable_drift_snapshot"}]}
        except Exception:
            drift = {"status": "unknown", "problems": [{"kind": "unreadable_drift_evidence"}]}
    lkg = dict(control.get("last_known_good") or {})
    lkg_manifest = dict(lkg.get("manifest") or {})
    if latest_complete_manifest is None and lkg_manifest.get("complete") is True:
        latest_complete_manifest = lkg_manifest
    return {
        "circuit_breaker": breaker,
        "lock_owner": lock_owner,
        "active_transactions": active,
        "queued_candidates": queued,
        "last_known_good_release": lkg.get("release_id"),
        "last_known_good_revision": lkg_manifest.get("revision"),
        "current_complete_manifest_revision": (
            latest_complete_manifest.get("revision") if latest_complete_manifest else None
        ),
        "control_state_updated_at": control.get("updated_at"),
        # A bounded, non-secret summary of the existing Root revalidation.
        # Never used for deploy/approval authority from the GitHub board.
        "last_revalidation": {
            key: (control.get("last_revalidation") or {}).get(key)
            for key in ("complete", "revision", "host_revision", "host_release", "observed_at")
        } if control.get("schema_version") == "1.0" else {},
        "desired_state_drift_status": drift.get("status", "unknown"),
        "desired_state_drift_problem_count": len(drift.get("problems") or []) if drift else None,
        "desired_state_drift_observed_at": drift.get("observed_at"),
    }


# Evidence-only: the canonical production closeout publisher records a host
# observation in issue #526 before its documentation PR can merge. The GitHub
# schedule uses older main-branch docs; it must not replace a newer observation
# with an older one. This marker is NOT release authority or an attestation.
HOST_PRODUCTION_REPORT_MARKER = "<!-- jason-host-production-report:v1 -->"
PRODUCTION_HEADER_FIELDS = (
    "Production revision",
    "Production revision basis",
    "Production health",
    "Production evidence observed",
    "Production evidence freshness",
    "Production circuit breaker",
    "Production lock owner",
    "Active production transaction",
    "Queued production candidates",
    "Last-known-good release",
    "Last-known-good revision",
    "Current complete production manifest",
    "Desired-state drift",
)


def _board_header_field(body: str, field: str) -> str:
    # Only inspect the header, never a similarly named field in issue comments
    # or below release-attention (which contains arbitrary PR descriptions).
    header = body.split("## Release attention", 1)[0]
    match = re.search(
        rf"(?m)^\*\*{re.escape(field)}:\*\* (.*?)\s*$", header
    )
    return match.group(1).strip() if match else ""


def _observation_time(value: str) -> datetime | None:
    try:
        observed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if observed.tzinfo is None:
        return None
    return observed.astimezone(timezone.utc)


def native_production_advisory(
    documented: dict[str, Any],
    control: dict[str, Any],
    *,
    now: datetime,
    max_age_minutes: int,
) -> dict[str, Any]:
    """Prefer a later native Root revalidation over historical repository docs.

    Read-only presentation only. A last-known-good revision is NOT current
    operational fitness unless the revalidation, breaker, and drift are fresh.
    The GitHub-only workflow has no host readback and keeps its stale label.
    """
    rv = control.get("last_revalidation") or {}
    sha = str(rv.get("revision") or "")
    observed = _observation_time(str(rv.get("observed_at") or ""))
    doc_observed = _observation_time(str(documented.get("observed_at") or ""))
    if (rv.get("complete") is not True or not re.fullmatch(r"[0-9a-f]{40}", sha)
            or rv.get("host_revision") != sha
            or Path(str(rv.get("host_release") or "")).name != sha
            or control.get("last_known_good_revision") != sha
            or observed is None or observed > now + timedelta(minutes=2)
            or (doc_observed is not None and doc_observed > observed)):
        return documented
    age = max(0.0, (now - observed).total_seconds() / 60)
    drift_observed = _observation_time(str(control.get("desired_state_drift_observed_at") or ""))
    drift_age = ((now - drift_observed).total_seconds() / 60
                 if drift_observed is not None else float("inf"))
    breaker = control.get("circuit_breaker") or {}
    healthy = (age <= max_age_minutes
               and 0 <= drift_age <= max_age_minutes
               and breaker.get("state") == "closed"
               and breaker.get("revalidated_revision") == sha
               and control.get("desired_state_drift_status") == "pass"
               and control.get("desired_state_drift_problem_count") == 0)
    return {
        **documented,
        "revision": sha,
        "observed_at": observed.isoformat(),
        "status": "aligned_and_healthy" if healthy else "revalidation_required",
        "freshness": "fresh" if healthy else "stale_or_unverified",
        "evidence_age_minutes": round(age, 1),
        "source": "native_host_revalidation_advisory",
    }


def preserve_newer_host_board_observation(
    new_body: str,
    previous_body: str,
    *,
    now: datetime | None = None,
    max_age_minutes: int = 30,
) -> str:
    """Preserve a later HOST-PUBLISHED observation when scheduled GitHub
    publication is built from older documentation on main.

    Always recalculate its freshness. After TTL, fail closed and display
    UNKNOWN breaker/drift/transaction states rather than recycling green.
    The GH issue remains *advisory* and cannot influence release decisions.
    """
    if HOST_PRODUCTION_REPORT_MARKER not in previous_body:
        return new_body
    prior_sha = _board_header_field(previous_body, "Production revision").strip("`")
    if not re.fullmatch(r"[0-9a-f]{40}", prior_sha):
        return new_body
    prior = _observation_time(_board_header_field(previous_body, "Production evidence observed"))
    current = _observation_time(_board_header_field(new_body, "Production evidence observed"))
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    if prior is None or prior > now + timedelta(minutes=2):
        return new_body
    if current is not None and prior < current:
        return new_body

    age_minutes = max(0.0, (now - prior).total_seconds() / 60.0)
    stale = age_minutes > max_age_minutes
    replacement = {
        field: _board_header_field(previous_body, field)
        for field in PRODUCTION_HEADER_FIELDS
    }
    if any(not replacement[field] for field in (
        "Production revision", "Production health", "Production evidence observed",
    )):
        return new_body
    if stale:
        replacement["Production health"] = "revalidation_required"
        replacement["Production evidence freshness"] = (
            f"stale ({age_minutes:.1f} minutes old; no new host verification)"
        )
        for field in (
            "Production circuit breaker", "Production lock owner",
            "Active production transaction", "Queued production candidates",
            "Desired-state drift",
        ):
            replacement[field] = "unknown (host evidence stale)"
    else:
        # Host publication is an observation, never continuously live state.
        replacement["Production evidence freshness"] = (
            f"fresh host observation ({age_minutes:.1f} minutes old)"
        )

    def update_line(match: re.Match[str]) -> str:
        field = match.group(1)
        return f"**{field}:** {replacement[field]}  "

    pattern = r"(?m)^\*\*(" + "|".join(re.escape(x) for x in PRODUCTION_HEADER_FIELDS) + r"):\*\* .*?$"
    header, separator, remainder = new_body.partition("## Release attention")
    header = re.sub(pattern, update_line, header)
    new_body = header + separator + remainder
    return new_body.rstrip() + "\n\n" + HOST_PRODUCTION_REPORT_MARKER + "\n"


HOST_DEVELOPMENT_ADMISSION_MARKER = "<!-- jason-host-development-admission:v1 -->"
DEVELOPMENT_BOARD_HEADER = "## Development dependency admission (host evidence)"
DEVELOPMENT_BOARD_NEXT = "## Open support defects"


def preserve_fresh_host_development_admission(
    new_body: str, previous_body: str, *,
    max_age_minutes: int = 30,
    now: datetime | None = None,
) -> str:
    """Keep fresh host dependency evidence visible across GH-only refreshes.

    The GitHub control board is advisory only and never feeds source claims,
    production-state decisions, or release approval.
    """
    if HOST_DEVELOPMENT_ADMISSION_MARKER not in previous_body:
        return new_body
    def section(body: str) -> str:
        before, boundary, remainder = body.partition(DEVELOPMENT_BOARD_HEADER)
        if not boundary:
            return ""
        content, next_boundary, _ = remainder.partition(DEVELOPMENT_BOARD_NEXT)
        if not next_boundary or len(content) > 6000 or len(content.splitlines()) > 45:
            return ""
        return content
    prior = section(previous_body)
    if not prior or prior.count(HOST_DEVELOPMENT_ADMISSION_MARKER) != 1:
        return new_body
    match = re.search(r"(?m)^- Claim snapshot observed: [`]([^`]+)[`];", prior)
    if not match:
        return new_body
    observed = _observation_time(match.group(1))
    now = now or datetime.now(timezone.utc)
    if observed is None:
        return new_body
    age_seconds = (now - observed).total_seconds()
    if not -120 <= age_seconds <= max_age_minutes * 60:
        return new_body
    allowed_lines = [
        "- Claim snapshot observed:", "- Active or integration-reserved development:",
        "- **Blocked by dependency**:", "- **Unclassified active work**",
        HOST_DEVELOPMENT_ADMISSION_MARKER,
    ]
    for line in prior.splitlines():
        line = line.strip()
        if line and not (line.startswith("- `DEV-")
                         or any(line.startswith(prefix) for prefix in allowed_lines)):
            return new_body
    current = section(new_body)
    if current and HOST_DEVELOPMENT_ADMISSION_MARKER in current:
        current_match = re.search(r"(?m)^- Claim snapshot observed: [`]([^`]+)[`];", current)
        if current_match:
            newer = _observation_time(current_match.group(1))
            if newer and newer >= observed:
                return new_body
    before, boundary, remainder = new_body.partition(DEVELOPMENT_BOARD_HEADER)
    if not boundary:
        return new_body
    _, next_boundary, after = remainder.partition(DEVELOPMENT_BOARD_NEXT)
    if not next_boundary:
        return new_body
    return before + boundary + prior + next_boundary + after


def latest_checks(check_runs: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for check in check_runs:
        name = str(check.get("name", ""))
        if not name:
            continue
        if name not in latest or int(check.get("id", 0)) > int(latest[name].get("id", 0)):
            latest[name] = check
    return latest


def summarize_required_checks(
    required: list[str], check_runs: list[dict[str, Any]]
) -> tuple[str, str, list[str]]:
    latest = latest_checks(check_runs)
    failures: list[str] = []
    pending: list[str] = []
    missing: list[str] = []
    passed = 0

    for name in required:
        check = latest.get(name)
        if check is None:
            missing.append(name)
            continue
        if check.get("status") != "completed":
            pending.append(name)
            continue
        if check.get("conclusion") == "success":
            passed += 1
        else:
            failures.append(name)

    if failures:
        state = "failing"
    elif missing:
        state = "missing"
    elif pending:
        state = "pending"
    else:
        state = "passed"

    detail = failures or missing or pending
    return state, f"{passed}/{len(required)}", detail


def parse_support(text: str) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    for raw in text.splitlines():
        match = SUPPORT_ROW.match(raw)
        if not match:
            continue
        item_id, priority, status, title = (part.strip() for part in match.groups())
        low = status.lower()
        if any(word in low for word in ("resolved", "closed", "reclassified")):
            continue
        items.append(
            {"id": item_id, "priority": priority, "status": status, "title": title}
        )
    return items


def parse_todos(text: str) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for raw in text.splitlines():
        heading = TODO_HEADING.match(raw)
        if heading:
            if current:
                items.append(current)
            current = {"id": heading.group(1), "title": heading.group(2)}
            continue
        if current:
            field = FIELD.match(raw)
            if field:
                current[field.group(1).lower()] = field.group(2).strip()
    if current:
        items.append(current)

    excluded = ("blocked", "implemented", "retired", "rejected", "complete")
    return [
        item
        for item in items
        if not any(word in item.get("status", "").lower() for word in excluded)
    ]


def release_attention(pr_states: list[dict[str, Any]]) -> str:
    candidates = [
        pr
        for pr in pr_states
        if pr.get("recent") and pr["state"] in {"Blocked", "Needs revalidation"}
    ]
    if candidates:
        pr = candidates[0]
        return (
            f"Reconcile PR #{pr['number']} ({pr['title']}) before considering it for promotion. "
            "Independent development may continue in separate workstreams."
        )
    return "No recently active PR currently requires release-lane reconciliation."


def support_repair_prs(pulls: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    repairs: dict[str, dict[str, Any]] = {}
    for pr in pulls:
        body = str(pr.get("body") or "")
        release = re.search(
            r"(?im)^\s*-\s*Release class\s*:\s*autonomous-repair-candidate\s*$",
            body,
        )
        support = re.search(
            r"(?im)^\s*-\s*Support item\s*:\s*(SUPPORT-[A-Z]+-[0-9]+)\s*$",
            body,
        )
        if not release or not support:
            continue
        item_id = support.group(1).upper()
        repairs[item_id] = {
            "number": int(pr["number"]),
            "title": str(pr.get("title") or ""),
            "url": str(pr.get("html_url") or ""),
            "draft": bool(pr.get("draft")),
        }
    return repairs


def development_recommendation(
    support: list[dict[str, str]],
    todos: list[dict[str, str]],
) -> str:
    for priority in ("P0", "P1", "P2", "P3"):
        candidates = [item for item in support if item["priority"] == priority]
        if candidates:
            item = candidates[0]
            return f"Address {item['id']} ({item['title']}) — open {priority} support defect."

    for priority in ("P0", "P1", "P2", "P3"):
        candidates = [item for item in todos if item.get("priority") == priority]
        if candidates:
            item = candidates[0]
            return (
                f"Consider {item['id']} ({item['title']}) next. "
                "This is advisory; roadmap authority remains human."
            )

    return "No unblocked roadmap recommendation was derived from the current governed sources."


def classify_pr(
    pr: dict[str, Any],
    compare: dict[str, Any],
    check_state: str,
    preprod_configured: bool,
) -> str:
    if pr.get("draft"):
        return "In development"
    if int(compare.get("behind_by", 0) or 0) > 0:
        return "Needs revalidation"
    if check_state in {"failing", "missing"}:
        return "Blocked"
    if check_state == "pending":
        return "Validating"
    if check_state == "passed":
        return "Pre-prod ready" if preprod_configured else "CI-ready"
    return "In development"


def collect(api: Api, config: dict[str, Any]) -> dict[str, Any]:
    base = str(config["base_branch"])
    main = api.request(f"/branches/{urllib.parse.quote(base, safe='')}")
    main_sha = str(main["commit"]["sha"])
    pulls = api.paged(
        f"/pulls?state=open&base={urllib.parse.quote(base, safe='')}&sort=updated&direction=desc"
    )
    required = list(config["required_checks"])
    now = datetime.now(timezone.utc)
    active_cutoff = now - timedelta(days=int(config.get("active_overlap_days", 7)))
    display_cutoff = now - timedelta(days=int(config.get("active_display_days", 3)))

    pr_states: list[dict[str, Any]] = []
    active_files: dict[int, set[str]] = {}

    # The control board displays only recently updated PRs, and overlap
    # detection is explicitly limited by active_overlap_days. Exhaustively
    # comparing/checking every historical open PR is unnecessary, grows
    # without bound (123 open PRs in production), and can fail the *entire*
    # production release during documentation publication. Preserve every
    # open PR in the older count and support-repair correlation, but require
    # fresh remote checks for every PR actually displayed.
    #
    # Independent reads use a bounded worker pool; neither approval authority
    # nor release gates are inferred from results that were not checked.
    def inspect(pr: dict[str, Any]) -> tuple[dict[str, Any], set[str] | None]:
        number = int(pr["number"])
        updated = datetime.fromisoformat(str(pr["updated_at"]).replace("Z", "+00:00"))
        recent = updated >= display_cutoff
        files: set[str] | None = None

        if recent:
            head_sha = str(pr["head"]["sha"])
            compare = api.request(f"/compare/{main_sha}...{head_sha}")
            checks = api.paged(f"/commits/{head_sha}/check-runs", key="check_runs")
            check_state, check_count, _ = summarize_required_checks(required, checks)
            state = classify_pr(
                pr, compare, check_state,
                bool(config.get("preproduction", {}).get("configured", False)),
            )
            behind_by: int | None = int(compare.get("behind_by", 0) or 0)
        else:
            # Do not assert health/drift for PRs that have not been checked.
            # When resumed, they must be revalidated against protected main.
            check_state, check_count = "not_checked_stale", "not checked"
            behind_by = None
            state = "In development" if pr.get("draft") else "Needs revalidation"

        if updated >= active_cutoff:
            response = api.paged(f"/pulls/{number}/files")
            files = {
                str(item["filename"])
                for item in response if sensitive(str(item["filename"]))
            }

        return {
            "number": number,
            "title": str(pr["title"]),
            "url": str(pr["html_url"]),
            "updated_at": str(pr["updated_at"]),
            "head_sha": str(pr["head"]["sha"]),
            "behind_by": behind_by,
            "check_state": check_state,
            "check_count": check_count,
            "check_detail": [] if recent else ["revalidation required before merge"],
            "state": state,
            "recent": recent,
        }, files

    with ThreadPoolExecutor(max_workers=6) as executor:
        # executor.map preserves repository listing order for release-attention
        # prioritization; any GitHub read failure still propagates and blocks
        # publication rather than claiming a false healthy board.
        for result, files in executor.map(inspect, pulls):
            pr_states.append(result)
            if files is not None:
                active_files[result["number"]] = files

    overlaps: list[dict[str, Any]] = []
    numbers = sorted(active_files)
    for index, left in enumerate(numbers):
        for right in numbers[index + 1 :]:
            shared = sorted(active_files[left] & active_files[right])
            if shared:
                overlaps.append({"left": left, "right": right, "files": shared})

    production = load_json(AUTOMATED_CHANGE_STATE)
    production_view = production_health_view(
        production.get("production", {}),
        max_age_minutes=int(
            config.get("production", {}).get("health_evidence_max_age_minutes", 30)
        ),
        now=now,
    )
    release_view = release_control_view()
    production_view = native_production_advisory(
        production_view, release_view, now=now,
        max_age_minutes=int(config.get("production", {}).get("health_evidence_max_age_minutes", 30)),
    )
    roadmap = load_json(ROADMAP_STATUS)
    support = parse_support(SUPPORT.read_text(encoding="utf-8"))
    repair_prs = support_repair_prs(pulls)
    for item in support:
        repair = repair_prs.get(item["id"])
        if repair:
            item["repair_state"] = "repair_pr_active"
            item["repair_pr"] = str(repair["number"])
            item["repair_url"] = repair["url"]
        else:
            item["repair_state"] = "implementation_needed"
    todos = parse_todos(TODO_BACKLOG.read_text(encoding="utf-8"))

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "main_sha": main_sha,
        "production": production_view,
        "release_control": release_view,
        "development_admission": development_admission_view(now=now),
        "validated_source": production.get("validated_source", {}),
        "pr_states": pr_states,
        "overlaps": overlaps,
        "support": support,
        "todos": todos,
        "roadmap": roadmap,
        "release_attention": release_attention(pr_states),
        "development_recommendation": development_recommendation(support, todos),
        "older_open_pr_count": sum(1 for pr in pr_states if not pr.get("recent")),
        "preproduction": config.get("preproduction", {}),
        "parallel_development_policy": config.get("parallel_development_allowed"),
        "production_policy": config.get("production", {}),
        "autonomous_repair_policy": config.get("production", {}).get("autonomous_repair", {}),
        "support_autonomy_policy": config.get("support_autonomy", {}),
        "todo_autonomy_policy": config.get("todo_autonomy", {}),
    }


def render(board: dict[str, Any]) -> str:
    prod = board["production"]
    preprod = board["preproduction"]
    release_control = dict(board.get("release_control") or {})
    breaker = dict(release_control.get("circuit_breaker") or {})
    lock_owner = dict(release_control.get("lock_owner") or {})
    active_transactions = list(release_control.get("active_transactions") or [])
    queued_candidates = list(release_control.get("queued_candidates") or [])
    parallel_flag = board.get("parallel_development_policy")
    parallel_configured = "yes" if parallel_flag is True else "no" if parallel_flag is False else "unknown"
    lines = [
        "# Jason Development & Release Control Board",
        "",
        "> Derived evidence only. This board recommends and coordinates; it does not grant deployment, provider, or roadmap authority.",
        "",
        f"**Generated:** {board['generated_at']}  ",
        f"**Current main:** `{board['main_sha']}`  ",
        f"**Production revision:** `{prod.get('revision', 'unknown')}`  ",
        ("**Production revision basis:** native Root-protected last revalidation "
         "(advisory, subject to freshness)  " if prod.get("source") == "native_host_revalidation_advisory"
         else "**Production revision basis:** last recorded observation, not a fresh live host check  "),
        f"**Production health:** {prod.get('status', 'unknown')}  ",
        f"**Production evidence observed:** {prod.get('observed_at', 'unknown')}  ",
        f"**Production evidence freshness:** {prod.get('freshness', 'unknown')}"
        + (
            f" ({prod.get('evidence_age_minutes')} minutes old)  "
            if prod.get("evidence_age_minutes") is not None
            else "  "
        ),
        f"**Pre-production environment:** {'configured' if preprod.get('configured') else 'not configured'}  ",
        f"**Production circuit breaker:** {breaker.get('state', 'unknown')}  ",
        f"**Production lock owner:** {lock_owner.get('release_id', 'none')}  ",
        f"**Active production transaction:** {', '.join(active_transactions) if active_transactions else 'none'}  ",
        f"**Queued production candidates:** {', '.join(queued_candidates) if queued_candidates else 'none'}  ",
        f"**Last-known-good release:** {release_control.get('last_known_good_release') or 'unknown'}  ",
        f"**Last-known-good revision:** {release_control.get('last_known_good_revision') or 'unknown'}  ",
        f"**Current complete production manifest:** {release_control.get('current_complete_manifest_revision') or 'unknown'}  ",
        f"**Desired-state drift:** {release_control.get('desired_state_drift_status') or 'unknown'}"
        + (
            f" ({release_control.get('desired_state_drift_problem_count')} problem(s))  "
            if release_control.get("desired_state_drift_problem_count") is not None
            else "  "
        ),
        "",
        "## Release attention",
        "",
        board["release_attention"],
        "",
        "## Recommended next development",
        "",
        board["development_recommendation"],
        "",
        "## Recently active development",
        "",
        "| PR | State | Main drift | Required checks | Updated |",
        "| --- | --- | ---: | --- | --- |",
    ]
    recent_prs = [pr for pr in board["pr_states"] if pr.get("recent")]
    for pr in recent_prs:
        title = pr["title"].replace("|", "\\|")
        lines.append(
            f"| [#{pr['number']}]({pr['url']}) {title} | {pr['state']} | "
            f"{pr['behind_by']} behind | {pr['check_count']} ({pr['check_state']}) | "
            f"{pr['updated_at']} |"
        )
    if not recent_prs:
        lines.append("| — | No recently active PRs | — | — | — |")
    if board["older_open_pr_count"]:
        lines.append(
            f"\nOlder open PRs not shown: **{board['older_open_pr_count']}**. "
            "If resumed, they must reconcile with current main before merge."
        )

    lines.extend(["", "## Active implementation overlaps", ""])
    if board["overlaps"]:
        for overlap in board["overlaps"]:
            preview = ", ".join(f"`{path}`" for path in overlap["files"][:8])
            if len(overlap["files"]) > 8:
                preview += f", … (+{len(overlap['files']) - 8} more)"
            lines.append(
                f"- PR #{overlap['left']} and PR #{overlap['right']}: {preview}"
            )
    else:
        lines.append("- No active implementation-sensitive file overlaps detected.")

    lines.extend(["", "## Development dependency admission (host evidence)", ""])
    admission = board.get("development_admission") or {"status": "not_verified"}
    if admission.get("status") != "read_only_verified_snapshot":
        lines.append("- **Not verified**: fresh host claim evidence is unavailable. "
                     "The board cannot infer an idle or conflict-free engineering queue.")
    else:
        lines.append(f"- Claim snapshot observed: `{admission['observed_at']}`; "
                     "read-only evidence, not deployment authority.")
        active = admission.get("active") or []
        lines.append("- Active or integration-reserved development: " +
                     (", ".join(f"`{x}`" for x in active[:24]) if active else "none in fresh host snapshot"))
        for work_id, conflicts in list((admission.get("editor_holds") or {}).items())[:20]:
            lines.append(f"- **Blocked by dependency**: `{work_id}` waiting on " +
                         ", ".join(f"`{x}`" for x in conflicts[:12]))
        for work_id, state in list((admission.get("queued_holds") or {}).items())[:20]:
            lines.append(f"- `{work_id}`: {state}")
        unclassified = admission.get("unclassified") or []
        if unclassified:
            lines.append("- **Unclassified active work** (new admissions fail closed): " +
                         ", ".join(f"`{x}`" for x in unclassified[:24]))
        lines.append("<!-- jason-host-development-admission:v1 -->")

    lines.extend(["", "## Open support defects", ""])
    if board["support"]:
        for item in board["support"][:12]:
            repair = (
                f"; repair PR #{item['repair_pr']} active"
                if item.get("repair_state") == "repair_pr_active"
                else "; implementation needed"
            )
            lines.append(
                f"- **{item['priority']} {item['id']}** — {item['title']} "
                f"_(status: {item['status']}{repair})_"
            )
    else:
        lines.append("- No open support defects were parsed from SUPPORT.md.")

    lines.extend(["", "## Unblocked roadmap candidates", ""])
    if board["todos"]:
        for item in board["todos"][:12]:
            lines.append(
                f"- **{item.get('priority', '?')} {item['id']}** — {item['title']} "
                f"_(status: {item.get('status', 'unknown')})_"
            )
    else:
        lines.append("- No unblocked TODO candidates were parsed.")

    support_autonomy = board.get("support_autonomy_policy", {})
    lines.extend(["", "## Support-list autonomy", ""])
    lines.append(
        f"- Native autonomous support repair enabled: **{'yes' if support_autonomy.get('enabled') else 'no'}**."
    )
    lines.append(
        f"- Owner-approved standing support workflow: **{'yes' if support_autonomy.get('owner_approved') else 'no'}**."
    )
    lines.append(
        f"- Maximum active support repairs: **{support_autonomy.get('max_active_items', 0)}**."
    )
    lines.append(
        f"- Native repository implementation worker: **{'yes' if support_autonomy.get('native_repository_implementation_worker') else 'no'}**."
    )
    lines.append(
        "- Closure requires explicit production acceptance evidence; merge/deploy alone never closes a support item."
    )

    todo_autonomy = board.get("todo_autonomy_policy", {})
    lines.extend(["", "## TODO engineering autonomy", ""])
    lines.append(
        f"- Governed TODO intake enabled: **{'yes' if todo_autonomy.get('enabled') else 'no'}**."
    )
    lines.append(
        f"- Standing owner approval for actionable TODO intake: **{'yes' if todo_autonomy.get('owner_approved') else 'no'}**."
    )
    lines.append(
        "- Eligible statuses: **"
        + ", ".join(str(value) for value in todo_autonomy.get("eligibility_statuses", []))
        + "**."
    )
    lines.append(
        f"- Maximum open TODO engineering issues: **{todo_autonomy.get('max_open_todo_issues', 0)}**."
    )
    lines.append(
        "- TODO completion requires Release Manager production verification and state **closed**."
    )
    lines.append(
        "- Protected-core production approval remains exact-owner-approval only."
    )

    lines.extend(
        [
            "",
            "## Release lane",
            "",
            f"- Configured parallel development (not work admission): **{parallel_configured}**.",
            "- Effective development concurrency admission: **not verified by this advisory board; current production-health and dependency gates must independently pass**.",
            f"- Configured production promotion serialized: **{'yes' if board['production_policy'].get('serialized_promotion') else 'no'}**.",
            "- Effective normal-release approval: **not verified by this advisory board; consult the current native Root policy and exact signed decision before action**.",
            f"- Legacy coordinator normal-release approval flag (configuration only): **{'yes' if board['production_policy'].get('human_approval_required') else 'no'}**.",
            f"- Configured autonomous repair classification (not a grant): **{'yes' if board['autonomous_repair_policy'].get('classification_enabled') else 'no'}**.",
            f"- Legacy autonomous-repair approval flag (configuration only): **{'yes' if board['autonomous_repair_policy'].get('human_approval_required_when_eligible') else 'no'}**.",
            f"- Configured autonomous repair production execution (not a grant): **{'yes' if board['autonomous_repair_policy'].get('automatic_execution_enabled') else 'no'}**.",
            f"- Configured autonomous repair blocker (not live Root readback): {board['autonomous_repair_policy'].get('execution_blocker', 'none')}.",
            "- A CI-ready PR is not production-ready when pre-production is not configured.",
            "- Production promotion must use an exact merged main SHA and the governed release preflight.",
        ]
    )
    body = "\n".join(lines).rstrip() + "\n"
    if prod.get("source") == "native_host_revalidation_advisory":
        body += "\n" + HOST_PRODUCTION_REPORT_MARKER + "\n"
    return body


def publish(
    api: Api,
    issue_number: int,
    body: str,
    *,
    max_age_minutes: int = 30,
    now: datetime | None = None,
) -> None:
    if not api.token:
        raise RuntimeError("GITHUB_TOKEN is required to publish the control board")
    # A host-verified publication is allowed to precede its generated
    # documentation PR merge. Scheduled GitHub refreshes may not regress
    # that evidence to an older main-branch snapshot.
    existing = api.request(f"/issues/{issue_number}")
    previous = str(existing.get("body") or "")
    body = preserve_newer_host_board_observation(
        body, previous, max_age_minutes=max_age_minutes, now=now,
    )
    body = preserve_fresh_host_development_admission(
        body, previous, max_age_minutes=max_age_minutes, now=now,
    )
    api.request(f"/issues/{issue_number}", method="PATCH", payload={"body": body})


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--repository", default=os.environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument("--token", default=os.environ.get("GITHUB_TOKEN", ""))
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    if not args.repository:
        raise SystemExit("ERROR: repository is required via --repository or GITHUB_REPOSITORY")

    config = load_json(args.config)
    api = Api(args.repository, args.token)
    board = collect(api, config)
    body = render(board)
    if args.output:
        args.output.write_text(body, encoding="utf-8")
    else:
        print(body)

    if args.publish:
        publish(
            api, int(config["control_board_issue"]), body,
            max_age_minutes=int(config.get("production", {}).get("health_evidence_max_age_minutes", 30)),
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
