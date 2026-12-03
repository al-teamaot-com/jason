"""Source-reviewed, expiring bounded-plan acceptance on the existing approval core.

No HTTP endpoint, separate worker, identity, grant, direct provider access or
fabricated decision. An authorized operator issues each exact test once; the
normal live Teams callback and canonical continuation perform the work.
"""
from __future__ import annotations

import argparse
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import logging
import os
import sqlite3
import stat
import tempfile
from pathlib import Path
import re
from typing import Mapping

CONFIG = Path(__file__).resolve().parents[4] / 'config'
MANIFEST = 'universal-approval-pilot-v1.json'
POLICY = 'universal-approval-internal-pilot-v1.json'
DEFAULT_POLICY = '/var/lib/jason/authority/universal-approval-policy.json'
REGISTRY_POLICY_SEED = 'universal-approval-policy-v2.json'
logger = logging.getLogger(__name__)


def load_campaign(config: Path = CONFIG, *, now: datetime | None = None) -> dict | None:
    path = config / MANIFEST
    if not path.exists():
        return None
    if path.is_symlink() or path.stat().st_size > 16384:
        raise ValueError('invalid bounded pilot manifest')
    doc = json.loads(path.read_text())
    if doc.get('schema_version') not in {'1.0', '2.0'} or type(doc.get('enabled')) is not bool:
        raise ValueError('invalid pilot activation schema')
    if not doc['enabled']:
        return None
    stamp = datetime.fromisoformat(doc['expires_at'].replace('Z', '+00:00'))
    now = now or datetime.now(timezone.utc)
    if stamp.tzinfo is None or now.tzinfo is None:
        raise ValueError('pilot expiration must be timezone-aware')
    if now >= stamp:
        return None
    policy = config / POLICY
    if (doc.get('policy_file') != POLICY or policy.is_symlink()
            or policy.stat().st_size > 65536
            or hashlib.sha256(policy.read_bytes()).hexdigest() != doc.get('policy_sha256')):
        raise ValueError('source-pinned pilot policy digest mismatch')
    if doc['schema_version'] == '1.0':
        if set(doc.get('cases', {})) != {'deny', 'approve'}:
            raise ValueError('legacy pilot must contain exactly the two reviewed cases')
    else:
        # A completed separate live denial canary need not be repeated merely
        # to exercise one reviewed multi-step execution. Denying the actual
        # card still terminates the case without provider execution.
        if set(doc.get('cases', {})) != {'approve'}:
            raise ValueError('execution pilot requires one reviewed approval case')
        item = doc['cases']['approve']
        if (set(item) != {'approval_id','title','summary','steps'}
                or not isinstance(item['steps'], list) or not 1 <= len(item['steps']) <= 32
                or any(not isinstance(step, dict) or set(step) - {'execution_id','capability','arguments','client_id'}
                       or not {'execution_id','capability','arguments'} <= set(step) for step in item['steps'])
                or len({step['execution_id'] for step in item['steps']}) != len(item['steps'])):
            raise ValueError('invalid reviewed execution steps')
    return doc


def settings_defaults(environ: Mapping[str, str], config: Path = CONFIG, *, now=None,
                      persistent_policy: Path = Path(DEFAULT_POLICY),
                      mcp_native_registration_loader=None) -> tuple[str, str]:
    # Explicit OFF in isolated preproduction always wins. This never modifies
    # deployment environment or widens an existing operator-selected policy.
    if 'JASON_UNIVERSAL_APPROVAL_MODE' in environ:
        return (environ['JASON_UNIVERSAL_APPROVAL_MODE'].strip().lower(),
                environ.get('JASON_UNIVERSAL_APPROVAL_POLICY', DEFAULT_POLICY))
    # MCP normally remains off: it is not the Teams callback or maintenance
    # worker. The exception is an independently admitted native approval
    # registration on the existing Root-owned readback volume, bound to the
    # *same* enabled canonical policy as Runtime. Both records are configuration,
    # not a provider, requester flag, extra grant or a second approval system.
    if 'JASON_MCP_RESOURCE_URL' in environ:
        if (re.fullmatch(r'[0-9a-f]{40}', environ.get('JASON_SOURCE_REVISION', '')) is None
                or persistent_policy.is_symlink() or not persistent_policy.is_file()):
            return 'off', DEFAULT_POLICY
        try:
            from .native_approval_boundary import read_registration
            from .universal_teams_approval import UniversalApprovalPolicyFile
            loader = mcp_native_registration_loader or read_registration
            native = loader()
            if (not isinstance(native, dict) or native.get('schema_version') != '2.0'
                    or native.get('ready') is not True
                    or native.get('requester_identity_id') != 'jason-autonomy-worker'
                    or not native.get('contracts')
                    or persistent_policy.stat().st_mode & 0o077):
                return 'off', DEFAULT_POLICY
            policy = UniversalApprovalPolicyFile(persistent_policy)
            doc = policy.document()
            if (doc.get('schema_version') == '2.0' and doc.get('enabled') is True
                    and policy.digest() == native.get('policy_digest')):
                return 'enforced', str(persistent_policy)
        except (OSError, PermissionError, ValueError, TypeError, KeyError):
            # Invalid or missing native registration never widens MCP authority.
            # The independent Root health/readback gate will reject activation.
            pass
        return 'off', DEFAULT_POLICY
    if re.fullmatch(r'[0-9a-f]{40}', environ.get('JASON_SOURCE_REVISION', '')) is None:
        return 'off', DEFAULT_POLICY
    # A separately reviewed, persistent operator policy supersedes the old
    # expiring campaign. It lives on the existing authority volume and can be
    # atomically updated without rebuilding the image. Never create or modify
    # that policy here and never fall back to the pilot after an invalid edit.
    if persistent_policy.exists() or persistent_policy.is_symlink():
        from .universal_teams_approval import UniversalApprovalPolicyFile
        if persistent_policy.is_symlink() or persistent_policy.stat().st_mode & 0o077:
            raise ValueError('persistent approval policy must be private and not a symlink')
        doc = UniversalApprovalPolicyFile(persistent_policy).document()
        if doc['schema_version'] != '2.0':
            raise ValueError('persistent registry approval policy requires schema 2.0')
        return ('enforced' if doc['enabled'] else 'off', str(persistent_policy))
    if (config / REGISTRY_POLICY_SEED).exists():
        # Once the reviewed registry release is installed, losing the private
        # policy disables approvals. Never revive a historical pilot on restart.
        return 'off', str(persistent_policy)
    campaign = load_campaign(config, now=now)
    if campaign is None:
        return 'off', DEFAULT_POLICY
    return 'enforced', str(config / POLICY)


def initialize_registry_policy(environ: Mapping[str, str], config: Path = CONFIG, *,
        persistent_policy: Path = Path(DEFAULT_POLICY), database_path: Path | None = None) -> str:
    """One-time, source-reviewed startup migration on existing durable volumes.

    Called only from the real runtime entry point, not settings inspection,
    arbitrary CLI calls or workers. A deployment scope must disclose this
    initial private config creation. Preserve any existing operator policy and
    never recreate a missing file after initialization; retain the migration
    receipt in the existing universal approval database.
    """
    seed = config / REGISTRY_POLICY_SEED
    revision = environ.get('JASON_SOURCE_REVISION', '')
    if ('JASON_UNIVERSAL_APPROVAL_MODE' in environ or 'JASON_UNIVERSAL_APPROVAL_POLICY' in environ
            or 'JASON_MCP_RESOURCE_URL' in environ or re.fullmatch(r'[0-9a-f]{40}', revision) is None
            or not seed.exists()):
        return 'not_selected'
    from .universal_teams_approval import UniversalApprovalPolicyFile
    seed_doc = UniversalApprovalPolicyFile(seed).document()
    if seed_doc['schema_version'] != '2.0' or not seed_doc['enabled']:
        return 'not_enabled'
    # No implicit mkdir or new database. This migration is intended for the
    # already deployed approval service and its existing protected storage.
    db = database_path or Path(environ.get('JASON_UNIVERSAL_APPROVAL_DB',
                                         '/var/lib/jason/openclaw/universal-approvals.sqlite3'))
    if not db.exists() and not db.is_symlink():
        logger.warning('UNIVERSAL_APPROVAL_POLICY existing approval database unavailable; initialization not attempted')
        return 'existing_database_unavailable'
    for path, regular in ((persistent_policy.parent, False), (db, True)):
        info = path.lstat()
        if (not (stat.S_ISREG(info.st_mode) if regular else stat.S_ISDIR(info.st_mode))
                or info.st_uid != os.getuid() or info.st_mode & 0o077):
            raise PermissionError('registry policy migration requires existing private durable storage')
    seed_raw = seed.read_bytes()
    seed_digest = hashlib.sha256(seed_raw).hexdigest()
    if json.loads(seed_raw) != seed_doc:
        raise PermissionError('reviewed policy seed changed during initialization')
    name = str(persistent_policy)
    now = datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(db, timeout=5) as conn:
        conn.execute('BEGIN IMMEDIATE')
        conn.execute('CREATE TABLE IF NOT EXISTS universal_approval_policy_initialization ('
                     'policy_path TEXT PRIMARY KEY, source_revision TEXT NOT NULL, '
                     'source_sha256 TEXT NOT NULL, recorded_at TEXT NOT NULL, '
                     'state TEXT NOT NULL, effective_sha256 TEXT)')
        prior = conn.execute('SELECT state FROM universal_approval_policy_initialization WHERE policy_path=?',
                             (name,)).fetchone()
        if prior is not None:
            if not persistent_policy.exists():
                logger.error('UNIVERSAL_APPROVAL_POLICY missing after initialization; approvals disabled')
                return 'missing_after_initialization'
            return 'already_initialized'
        if persistent_policy.exists() or persistent_policy.is_symlink():
            existing = UniversalApprovalPolicyFile(persistent_policy).document()
            if existing['schema_version'] != '2.0' or persistent_policy.stat().st_mode & 0o077:
                raise PermissionError('existing persistent approval policy is not a private registry policy')
            effective = hashlib.sha256(persistent_policy.read_bytes()).hexdigest()
            conn.execute('INSERT INTO universal_approval_policy_initialization VALUES (?,?,?,?,?,?)',
                         (name, revision, seed_digest, now, 'existing_preserved', effective))
            return 'existing_preserved'
        # Reserve durably before any filesystem write. If the process dies,
        # it must not silently reinitialize a missing policy on restart.
        conn.execute('INSERT INTO universal_approval_policy_initialization VALUES (?,?,?,?,?,?)',
                     (name, revision, seed_digest, now, 'reserved', None))
    fd, temp = tempfile.mkstemp(prefix='.universal-approval-policy-', dir=persistent_policy.parent)
    try:
        with os.fdopen(fd, 'wb') as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(seed_raw)
            handle.flush()
            os.fsync(handle.fileno())
        # Atomic create without replacing an existing independently approved file.
        os.link(temp, persistent_policy, follow_symlinks=False)
        directory = os.open(persistent_policy.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        os.unlink(temp)
    if hashlib.sha256(persistent_policy.read_bytes()).hexdigest() != seed_digest:
        raise PermissionError('persistent approval policy initial readback mismatch')
    with sqlite3.connect(db, timeout=5) as conn:
        conn.execute('UPDATE universal_approval_policy_initialization SET state=?,effective_sha256=? '
                     'WHERE policy_path=? AND state=?',
                     ('installed', seed_digest, name, 'reserved'))
    logger.info('UNIVERSAL_APPROVAL_POLICY initialized source_revision=%s policy_version=%s sha256=%s',
                revision, seed_doc['policy_version'], seed_digest)
    return 'installed'


def issue_case(app, campaign: dict, case: str) -> dict:
    from autonomous_remediation.autonomous_principal import AutonomousPrincipal
    from kernel.execution_policy import DataHandlingPolicy, ExecutionBudget
    from orchestrator.contracts import OrchestrationMode, OrchestrationRequest
    if case not in campaign['cases']:
        raise ValueError('unknown pilot case')
    handler = app.universal_approval_handler
    if handler is None or handler.issuer is None:
        raise PermissionError('reviewed approval pilot is not active')
    item = campaign['cases'][case]
    approval_id = item['approval_id']
    existing = handler.requests.progress(approval_id)
    if existing is not None:
        return {'approval_id': approval_id, 'status': existing['state'], 'reissued': False}
    pending = handler.service.teams_flow.approval_service.repository.get(approval_id)
    if pending is not None:
        return {'approval_id': approval_id, 'status': pending.status.value, 'reissued': False}
    if case == 'approve' and 'deny' in campaign['cases']:
        denied = handler.service.teams_flow.approval_service.repository.get(
            campaign['cases']['deny']['approval_id'])
        if denied is None or denied.status.value != 'denied':
            raise PermissionError('the real Deny/no-action case must finish first')
    steps = item.get('steps', [item])
    requests = tuple(OrchestrationRequest(
        execution_id=step['execution_id'], correlation_id=step['execution_id'],
        principal_id=campaign['requester_id'], organization_id=campaign['organization_id'],
        capability_name=step['capability'], capability_version=None,
        requested_mode='deterministic', orchestration_mode=OrchestrationMode.EXECUTE,
        authority_allowed=False, approval_present=False, risk='low',
        data_handling=DataHandlingPolicy('internal', False, retention_allowed=True),
        budget=ExecutionBudget(Decimal('0.01'), maximum_attempts=1),
        arguments=step['arguments'], client_id=step.get('client_id'), permission_mode='execute',
        requester_kind='service', principal_attributes={'workload': campaign['requester_id']},
    ) for step in steps)
    issuer = replace(handler.issuer, approval_id_factory=lambda: approval_id)
    return issuer.submit_service_plan(
        requests=requests, principal=AutonomousPrincipal(
            campaign['requester_id'], campaign['organization_id']),
        title=item['title'], summary=item['summary'], production=True, ttl_seconds=1800)


def main() -> int:
    parser = argparse.ArgumentParser(description='Issue or inspect the exact bounded Teams pilot')
    parser.add_argument('action', choices=('deny', 'approve', 'status'))
    args = parser.parse_args()
    campaign = load_campaign()
    if campaign is None:
        raise PermissionError('source-reviewed pilot is disabled or expired')
    from .composition import RuntimeSettings, build_runtime_application
    settings = RuntimeSettings.from_env()
    if settings.universal_approval_mode != 'enforced' or settings.universal_approval_policy != CONFIG / POLICY:
        raise PermissionError('active runtime is not using the exact source-reviewed pilot policy')
    app = build_runtime_application(settings)
    if args.action == 'status':
        handler = app.universal_approval_handler
        result = {case: handler.requests.progress(item['approval_id'])
                  for case, item in campaign['cases'].items()}
    else:
        result = issue_case(app, campaign, args.action)
    print(json.dumps(result, sort_keys=True, default=str))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
