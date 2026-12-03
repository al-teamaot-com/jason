#!/usr/bin/env python3
"""Dormant default-off IT Glue MSA mapping admin, using existing readers.

The server is *not* a new Autotask/IT Glue API integration. It composes
Jason's already-implemented read connectors over the existing read-only
OpenBao AppRole and presents their metadata only through an authenticated
Grafana datasource proxy.

No production ledger write can be enabled by this launcher. A later exact
release must integrate the canonical approval verifier and a root-owned
authoritative write repository, with independently verified rollback.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for path in ("implementation", "implementation/runtime_service/src"):
    p = str(ROOT / path)
    if p not in sys.path:
        sys.path.insert(0, p)

from connectors.autotask.connector import AutotaskConnector
from connectors.core.http_transport import UrlLibJsonHttpTransport
from connectors.core.openbao_secrets import OpenBaoSecretResolver
from connectors.it_glue.connector import ItGlueConnector
from kernel.client_boundaries.sqlite import (
    SQLiteClientBoundaryStore, SQLiteClientBoundaryRepository,
)
from jason_runtime.itglue_msa_catalog import ExistingItGlueMsaCatalog
from jason_runtime.itglue_msa_mapping import GovernedMsaMapping, MsaPolicy
from jason_runtime.itglue_msa_control_http import make_handler


class SafeMetadataAudit:
    def record(self, event, *args):
        # No provider response bodies, password material or client contact
        # data are written. Uses existing Jason metadata-only connector events.
        if not isinstance(event, str) or len(event) > 128:
            raise ValueError("Invalid audit event")


class DenyWriteApproval:
    def approved(self, *, actor, scope_sha256, approval_reference):
        # A source-only read facade must not invent a parallel approval engine.
        return False


def _required_env(key: str) -> str:
    value = os.getenv(key, "").strip()
    if not value:
        raise PermissionError("MSA_REQUIRED_CONFIGURATION_ABSENT_" + key)
    return value


def _read_secret_file(env_key: str) -> str:
    path = Path(_required_env(env_key))
    if path.is_symlink() or not path.is_file():
        raise PermissionError("MSA_CONTROL_CREDENTIAL_PATH_NOT_REGULAR")
    value = path.read_text().strip()
    if len(value) < 32:
        raise PermissionError("MSA_CONTROL_SERVICE_CREDENTIAL_INVALID")
    return value


def _config():
    path = Path(_required_env("JASON_ITGLUE_MSA_POLICY_FILE"))
    payload = json.loads(path.read_text())
    if set(payload) != {
        "schema_version", "eligible_contract_policy", "candidate_company_ids",
        "mapping_profile", "default_write_enabled",
    } or payload["schema_version"] != "1.0":
        raise PermissionError("MSA_POLICY_SCHEMA_INVALID")
    if payload["mapping_profile"] != "manual-msa-reviewed-v1" or payload["default_write_enabled"] is not False:
        raise PermissionError("MSA_POLICY_WRITE_DEFAULT_MUST_BE_OFF")
    ids = payload["candidate_company_ids"]
    if not isinstance(ids, list) or len(ids) > 100 or any(type(i) is not int or i < 1 for i in ids):
        raise PermissionError("MSA_CANDIDATE_SCOPE_INVALID")
    return MsaPolicy.from_mapping(payload["eligible_contract_policy"]), tuple(ids)


def main():
    if os.getenv("JASON_ITGLUE_MSA_MAPPING_WRITE_PROFILE"):
        raise PermissionError("MSA_MAPPING_WRITE_PROFILE_NOT_AUTHORIZED_BY_READ_FACADE")
    policy, candidate_ids = _config()
    token = _read_secret_file("JASON_ITGLUE_MSA_CONTROL_TOKEN_FILE")
    owners = frozenset(x.strip().casefold() for x in _required_env(
        "JASON_ITGLUE_MSA_GRAFANA_OWNERS").split(",") if x.strip())
    identity = _required_env("JASON_ITGLUE_MSA_READER_PRINCIPAL_ID")
    # Preserve the two existing least-privilege provider READ identities.
    # A combined Autotask/ITGlue read AppRole is not available or authorized.
    at_role = Path(_required_env("JASON_ITGLUE_MSA_AUTOTASK_READ_ROLE_ID_FILE"))
    at_secret = Path(_required_env("JASON_ITGLUE_MSA_AUTOTASK_READ_SECRET_ID_FILE"))
    it_role = Path(_required_env("JASON_ITGLUE_MSA_ITGLUE_READ_ROLE_ID_FILE"))
    it_secret = Path(_required_env("JASON_ITGLUE_MSA_ITGLUE_READ_SECRET_ID_FILE"))
    for p in (at_role, at_secret, it_role, it_secret):
        if p.is_symlink() or not p.is_file():
            raise PermissionError("MSA_APPROVED_EXISTING_READ_APPROLE_REQUIRED")
    if (at_role, at_secret) == (it_role, it_secret):
        raise PermissionError("MSA_CROSS_PROVIDER_APPROLE_REUSE_DENIED")
    bao = _required_env("JASON_OPENBAO_URL")
    from connectors.core.openbao_secrets import DEFAULT_MAPPINGS, DEFAULT_FIELDS
    autotask_creds = OpenBaoSecretResolver(
        base_url=bao, role_id_path=at_role, secret_id_path=at_secret,
        mappings={"autotask.readonly": DEFAULT_MAPPINGS["autotask.readonly"]},
        allowed_fields={"autotask.readonly": DEFAULT_FIELDS["autotask.readonly"]},
    )
    itglue_creds = OpenBaoSecretResolver(
        base_url=bao, role_id_path=it_role, secret_id_path=it_secret,
        mappings={"it_glue.readonly": DEFAULT_MAPPINGS["it_glue.readonly"]},
        allowed_fields={"it_glue.readonly": DEFAULT_FIELDS["it_glue.readonly"]},
    )
    audit = SafeMetadataAudit()
    transport = UrlLibJsonHttpTransport()
    autotask = AutotaskConnector(secrets=autotask_creds, transport=transport, audit=audit)
    itglue = ItGlueConnector(secrets=itglue_creds, transport=transport, audit=audit)
    host = os.getenv("JASON_ITGLUE_MSA_ITGLUE_BASE_URL", "https://api.itglue.com")
    if host not in {
        "https://api.itglue.com",
        "https://api.eu.itglue.com",
        "https://api.au.itglue.com",
    }:
        raise PermissionError("MSA_ITGLUE_BASE_URL_DENIED")
    itglue.base_url = host
    inventory = ExistingItGlueMsaCatalog(
        autotask=autotask, itglue=itglue,
        actor_identity=identity, policy=policy,
    )
    repo_path = Path(_required_env("JASON_ITGLUE_MSA_CANONICAL_BOUNDARY_DB"))
    boundary_store = SQLiteClientBoundaryStore(repo_path, read_only=True)
    boundary_repo = SQLiteClientBoundaryRepository(boundary_store)
    control = GovernedMsaMapping(
        inventory=inventory, boundaries=boundary_repo, audit=audit,
        approval=DenyWriteApproval(), policy=policy,
    )
    handler = make_handler(
        control=control, service_token=token,
        allowed_owners=owners,
        candidate_ids=candidate_ids, write_enabled=False,
        organization_search=inventory.search_organizations,
    )
    bind = _required_env("JASON_ITGLUE_MSA_CONTROL_BIND")
    # This service is reachable only in an approved private observability
    # network. It must never be published on a public host port.
    if bind not in {"127.0.0.1", "0.0.0.0"}:
        raise PermissionError("MSA_CONTROL_BIND_NOT_ALLOWLISTED")
    port = int(os.getenv("JASON_ITGLUE_MSA_CONTROL_PORT", "9586"))
    if port != 9586:
        raise PermissionError("MSA_CONTROL_PORT_NOT_APPROVED")
    try:
        ThreadingHTTPServer((bind, port), handler).serve_forever()
    finally:
        boundary_store.close()


if __name__ == "__main__":
    main()
