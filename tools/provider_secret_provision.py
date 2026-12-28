from __future__ import annotations

import argparse
import getpass
import hashlib
import base64
import json
import os
import ssl
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence
from urllib import error, parse, request


PROVIDERS: dict[str, dict[str, object]] = {
    "openai": {
        "logical_name": "openai.semantic_intent",
        "secret_path": "secret/data/providers/openai/production/semantic-intent",
        "fields": ("api_key",),
        "required_fields": ("api_key",),
        "policy_name": "jason-openai-semantic-intent-read",
        "role_name": "jason-openai-semantic-intent-read",
        "connector_identity": "openai-semantic-intent",
        "credential_dir": Path(
            "/opt/jason/bootstrap/secrets/openbao/"
            "openai-semantic-intent-approle"
        ),
    },
    "openai_usage": {
        "logical_name": "openai.usage_reporting",
        "secret_path": "secret/data/providers/openai/production/usage-reporting",
        "fields": ("admin_api_key",),
        "required_fields": ("admin_api_key",),
        "policy_name": "jason-openai-usage-reporting-read",
        "role_name": "jason-openai-usage-reporting-read",
        "connector_identity": "openai-usage-reporting",
        "credential_dir": Path(
            "/opt/jason/bootstrap/secrets/openbao/"
            "openai-usage-reporting-approle"
        ),
    },
    "aws_ses": {
        "logical_name": "aws_ses.sendmail",
        "secret_path": "secret/data/connectors/aws-ses/production/sendmail",
        "fields": ("access_key_id", "secret_access_key", "session_token"),
        "required_fields": ("access_key_id", "secret_access_key"),
        "policy_name": "jason-aws-ses-sendmail-read",
        "role_name": "jason-aws-ses-sendmail-read",
        "connector_identity": "aws-ses-sendmail",
        "credential_dir": Path(
            "/opt/jason/bootstrap/secrets/openbao/aws-ses-sendmail-approle"
        ),
    },
    "autotask_write": {
        "logical_name": "autotask.write",
        "secret_path": "secret/data/connectors/autotask/production/write",
        "fields": ("username", "secret", "integration_code"),
        "required_fields": ("username", "secret", "integration_code"),
        "policy_name": "jason-autotask-write-secret-read",
        "role_name": "jason-autotask-write-secret-read",
        "connector_identity": "autotask-write",
        "credential_dir": Path(
            "/opt/jason/bootstrap/secrets/openbao/autotask-write-approle"
        ),
    },
    "datto_rmm": {
        "logical_name": "datto_rmm.readonly",
        "secret_path": "secret/data/connectors/datto-rmm/production/read-only",
        "fields": ("api_url", "api_key", "api_secret"),
        "policy_name": "jason-datto-rmm-read",
        "role_name": "jason-datto-rmm-read",
        "connector_identity": "datto-rmm-read",
        "credential_dir": Path(
            "/opt/jason/bootstrap/secrets/openbao/datto-rmm-read-approle"
        ),
    },
    "datto_edr": {
        "logical_name": "datto_edr.readonly",
        "secret_path": "secret/data/connectors/datto-edr/production/read-only",
        "fields": ("api_url", "api_token"),
        "required_fields": ("api_url", "api_token"),
        "policy_name": "jason-datto-edr-read",
        "role_name": "jason-datto-edr-read",
        "connector_identity": "datto-edr-read",
        # Both existing production containers mount these two files read-only as UID/GID 1000.
        "credential_gid": 1000,
        "credential_file_mode": 0o640,
        "credential_dir": Path(
            "/opt/jason/bootstrap/secrets/openbao/datto-edr-read-approle"
        ),
    },
    "it_glue": {
        "logical_name": "it_glue.readonly",
        "secret_path": "secret/data/connectors/it-glue/production/read-only",
        "fields": ("api_key",),
        "policy_name": "jason-itglue-read",
        "role_name": "jason-itglue-read",
        "connector_identity": "itglue-read",
        "credential_dir": Path(
            "/opt/jason/bootstrap/secrets/openbao/itglue-read-approle"
        ),
    },
    "it_glue_write": {
        # Owner-approved shared vendor credential, separate AppRole only.
        # Never collect, create, rotate or update the underlying key here.
        "shared_secret_provider": "it_glue",
        "logical_name": "it_glue.readwrite",
        "secret_path": "secret/data/connectors/it-glue/production/read-only",
        "fields": ("api_key",),
        "required_fields": ("api_key",),
        "policy_name": "jason-itglue-write-secret-read",
        "role_name": "jason-itglue-write-secret-read",
        "connector_identity": "itglue-write",
        "credential_dir": Path(
            "/opt/jason/bootstrap/secrets/openbao/itglue-write-approle"
        ),
    },
    "microsoft_graph": {
        "logical_name": "microsoft_graph.directory_read",
        "secret_path": "secret/data/connectors/microsoft-graph/production/directory-read",
        "fields": (
            "private_key_pem",
            "certificate_pem",
            "certificate_thumbprint",
            "generation",
        ),
        "policy_name": "jason-microsoft-graph-directory-read",
        "role_name": "jason-microsoft-graph-directory-read",
        "connector_identity": "microsoft-graph-directory-read",
        "credential_dir": Path(
            "/opt/jason/bootstrap/secrets/openbao/microsoft-graph-directory-read-approle"
        ),
    },
    "microsoft_graph_sharepoint": {
        "logical_name": "microsoft_graph.sharepoint_read",
        "secret_path": "secret/data/connectors/microsoft-graph/production/sharepoint-read",
        "fields": (
            "private_key_pem",
            "certificate_pem",
            "certificate_thumbprint",
            "generation",
        ),
        "policy_name": "jason-microsoft-graph-sharepoint-read",
        "role_name": "jason-microsoft-graph-sharepoint-read",
        "connector_identity": "microsoft-graph-sharepoint-read",
        "credential_dir": Path(
            "/opt/jason/bootstrap/secrets/openbao/microsoft-graph-sharepoint-read-approle"
        ),
    },
    "microsoft_graph_mail": {
        "logical_name": "microsoft_graph.mail_read",
        "secret_path": "secret/data/connectors/microsoft-graph/production/mail-read",
        "fields": (
            "private_key_pem",
            "certificate_pem",
            "certificate_thumbprint",
            "generation",
        ),
        "policy_name": "jason-microsoft-graph-mail-read",
        "role_name": "jason-microsoft-graph-mail-read",
        "connector_identity": "microsoft-graph-mail-read",
        "credential_dir": Path(
            "/opt/jason/bootstrap/secrets/openbao/microsoft-graph-mail-read-approle"
        ),
    },
    "microsoft_graph_group_read": {
        "create_only_secret": True,
        "logical_name": "microsoft_graph.group_read",
        "secret_path": "secret/data/connectors/microsoft-graph/production/group-read",
        "fields": ("private_key_pem", "certificate_pem", "certificate_thumbprint", "generation"),
        "policy_name": "jason-microsoft-graph-group-read",
        "role_name": "jason-microsoft-graph-group-read",
        "connector_identity": "microsoft-graph-group-read",
        "credential_dir": Path("/opt/jason/bootstrap/secrets/openbao/microsoft-graph-group-read-approle"),
    },
    "microsoft_graph_group_read_preprod": {
        "create_only_secret": True,
        "logical_name": "microsoft_graph.group_read",
        "secret_path": "secret/data/connectors/microsoft-graph/preproduction/group-read",
        "fields": ("private_key_pem", "certificate_pem", "certificate_thumbprint", "generation"),
        "policy_name": "jason-microsoft-graph-preprod-group-read",
        "role_name": "jason-microsoft-graph-preprod-group-read",
        "connector_identity": "microsoft-graph-preprod-group-read",
        "environment": "preproduction",
        "credential_dir": Path("/opt/jason-preprod/isolated-auth/openbao/microsoft-graph-group-read"),
    },
    "autotask_readonly_preprod": {
        "create_only_secret": True,
        "logical_name": "autotask.readonly",
        "secret_path": "secret/data/connectors/autotask/preproduction/read-only",
        "fields": ("username", "secret", "integration_code"),
        "required_fields": ("username", "secret", "integration_code"),
        "policy_name": "jason-autotask-preprod-read",
        "role_name": "jason-autotask-preprod-read",
        "connector_identity": "autotask-preprod-read",
        "environment": "preproduction",
        "credential_dir": Path("/opt/jason-preprod/isolated-auth/openbao/autotask-read-only"),
    },
    "microsoft_graph_group_write": {
        "create_only_secret": True,
        "logical_name": "microsoft_graph.group_write",
        "secret_path": "secret/data/connectors/microsoft-graph/production/group-write",
        "fields": ("private_key_pem", "certificate_pem", "certificate_thumbprint", "generation"),
        "policy_name": "jason-microsoft-graph-group-write",
        "role_name": "jason-microsoft-graph-group-write",
        "connector_identity": "microsoft-graph-group-write",
        "credential_dir": Path("/opt/jason/bootstrap/secrets/openbao/microsoft-graph-group-write-approle"),
    },
    "microsoft_graph_sharepoint_write": {
        "create_only_secret": True,
        "logical_name": "microsoft_graph.sharepoint_write",
        "secret_path": "secret/data/connectors/microsoft-graph/production/sharepoint-write",
        "fields": (
            "private_key_pem",
            "certificate_pem",
            "certificate_thumbprint",
            "generation",
        ),
        "required_fields": (
            "private_key_pem",
            "certificate_pem",
            "certificate_thumbprint",
            "generation",
        ),
        "policy_name": "jason-microsoft-graph-sharepoint-write",
        "role_name": "jason-microsoft-graph-sharepoint-write",
        "connector_identity": "microsoft-graph-sharepoint-write",
        "credential_dir": Path(
            "/var/lib/jason/runtime-secrets/openbao/microsoft-sharepoint-write-approle"
        ),
        "credential_uid": 0,
        "credential_gid": 1000,
        "credential_dir_mode": 0o750,
        "credential_file_mode": 0o640,
    },
    "kyocera_kfs": {
        "logical_name": "kyocera_kfs.readonly",
        "secret_path": "secret/data/connectors/kyocera-kfs/production/read-only",
        "fields": (
            "api_url",
            "request_from",
            "request_to",
            "authorization",
            "kfs_username",
            "kfs_password",
        ),
        "policy_name": "jason-kyocera-kfs-read",
        "role_name": "jason-kyocera-kfs-read",
        "connector_identity": "kyocera-kfs-read",
        "credential_dir": Path(
            "/opt/jason/bootstrap/secrets/openbao/kyocera-kfs-read-approle"
        ),
    },
    "backup_net": {
        "logical_name": "backup_net.readonly",
        "secret_path": "secret/data/connectors/backup-net/production/read-only",
        "fields": ("client_id", "client_secret"),
        "policy_name": "jason-backup-net-read",
        "role_name": "jason-backup-net-read",
        "connector_identity": "backup-net-read",
        "credential_dir": Path(
            "/var/lib/jason/runtime-secrets/openbao/backup-net-read-approle"
        ),
        "credential_uid": 0,
        "credential_gid": 1000,
        "credential_dir_mode": 0o750,
        "credential_file_mode": 0o640,
    },
    "backup_net_full_access": {
        "logical_name": "backup_net.fullaccess",
        "secret_path": "secret/data/connectors/backup-net/production/full-access",
        "fields": ("client_id", "client_secret"),
        "policy_name": "jason-backup-net-full-access",
        "role_name": "jason-backup-net-full-access",
        "connector_identity": "backup-net-full-access",
        "credential_dir": Path(
            "/var/lib/jason/runtime-secrets/openbao/backup-net-full-access-approle"
        ),
        "credential_uid": 0,
        "credential_gid": 1000,
        "credential_dir_mode": 0o750,
        "credential_file_mode": 0o640,
    },
    "dnsfilter": {
        "logical_name": "dnsfilter.readonly",
        "secret_path": "secret/data/connectors/dnsfilter/production/read-only",
        "fields": ("api_key",),
        "policy_name": "jason-dnsfilter-read",
        "role_name": "jason-dnsfilter-read",
        "connector_identity": "dnsfilter-read",
        "credential_dir": Path(
            "/var/lib/jason/runtime-secrets/openbao/dnsfilter-read-approle"
        ),
        "credential_uid": 0,
        "credential_gid": 1000,
        "credential_dir_mode": 0o750,
        "credential_file_mode": 0o640,
    },
    "darkwebid": {
        "logical_name": "darkwebid.runtime",
        "secret_path": "secret/data/connectors/darkwebid/production/runtime",
        "fields": ("username", "password"),
        "required_fields": ("username", "password"),
        "policy_name": "jason-darkwebid-secret-read",
        "role_name": "jason-darkwebid-secret-read",
        "connector_identity": "darkwebid",
        "credential_dir": Path(
            "/var/lib/jason/runtime-secrets/openbao/darkwebid-approle"
        ),
        "credential_uid": 0,
        "credential_gid": 1000,
        "credential_dir_mode": 0o750,
        "credential_file_mode": 0o640,
    },
    "saas_alerts": {
        "logical_name": "saas_alerts.readonly",
        "secret_path": "secret/data/connectors/saas-alerts/production/read-only",
        "fields": ("api_key", "partner_id"),
        "required_fields": ("api_key", "partner_id"),
        "policy_name": "jason-saas-alerts-read",
        "role_name": "jason-saas-alerts-read",
        "connector_identity": "saas-alerts-read",
        "credential_dir": Path(
            "/var/lib/jason/runtime-secrets/openbao/saas-alerts-read-approle"
        ),
        "credential_uid": 0,
        "credential_gid": 1000,
        "credential_dir_mode": 0o750,
        "credential_file_mode": 0o640,
    },
    "vulscan": {
        "logical_name": "vulscan.readonly",
        "secret_path": "secret/data/connectors/vulscan/production/read-only",
        "fields": ("api_key",),
        "required_fields": ("api_key",),
        "policy_name": "jason-vulscan-read",
        "role_name": "jason-vulscan-read",
        "connector_identity": "vulscan-read",
        "credential_dir": Path(
            "/var/lib/jason/runtime-secrets/openbao/vulscan-read-approle"
        ),
        "credential_uid": 0,
        "credential_gid": 1000,
        "credential_dir_mode": 0o750,
        "credential_file_mode": 0o640,
    },
    "quickbooks_development": {
        "logical_name": "quickbooks.oauth_client",
        "secret_path": "secret/data/connectors/quickbooks/development/oauth-client",
        "fields": ("client_id", "client_secret"),
        "required_fields": ("client_id", "client_secret"),
        "policy_name": "jason-quickbooks-development-oauth-client-read",
        "role_name": "jason-quickbooks-development-oauth-client-read",
        "connector_identity": "quickbooks-development-oauth-client",
        "environment": "development",
        "credential_dir": Path(
            "/var/lib/jason/runtime-secrets/openbao/"
            "quickbooks-development-oauth-client-approle"
        ),
        "credential_uid": 0,
        "credential_gid": 1000,
        "credential_dir_mode": 0o750,
        "credential_file_mode": 0o640,
    },
    "quickbooks_production": {
        "logical_name": "quickbooks.production.oauth_client",
        "secret_path": "secret/data/connectors/quickbooks/production/oauth-client",
        "fields": ("client_id", "client_secret", "token_key_b64"),
        "required_fields": ("client_id", "client_secret", "token_key_b64"),
        "policy_name": "jason-quickbooks-production-oauth-client-read",
        "role_name": "jason-quickbooks-production-oauth-client-read",
        "connector_identity": "quickbooks-production-oauth-client",
        "environment": "production",
        "credential_dir": Path(
            "/var/lib/jason/runtime-secrets/openbao/"
            "quickbooks-production-oauth-client-approle"
        ),
        "credential_uid": 0,
        "credential_gid": 1000,
        "credential_dir_mode": 0o750,
        "credential_file_mode": 0o640,
    },
    "constant_contact": {
        "logical_name": "constant_contact.oauth_client",
        "secret_path": "secret/data/connectors/constant-contact/production/oauth-client",
        "fields": ("client_id", "client_secret", "token_key_b64"),
        "required_fields": ("client_id", "client_secret", "token_key_b64"),
        "policy_name": "jason-constant-contact-oauth-client-read",
        "role_name": "jason-constant-contact-oauth-client-read",
        "connector_identity": "constant-contact-oauth-client",
        "environment": "production",
        "credential_dir": Path(
            "/var/lib/jason/runtime-secrets/openbao/"
            "constant-contact-oauth-client-approle"
        ),
        "credential_uid": 0,
        "credential_gid": 1000,
        "credential_dir_mode": 0o750,
        "credential_file_mode": 0o640,
    },

}

DEFAULT_ADDRESS = "http://127.0.0.1:8200"
DEFAULT_ADMIN_USERNAME = "al-admin"


class ProvisionError(RuntimeError):
    """Safe provisioning failure that must never contain secret values."""


def api_request(
    address: str,
    api_path: str,
    *,
    method: str,
    payload: Mapping[str, Any] | None = None,
    token: str | None = None,
    allow_empty: bool = False,
) -> dict[str, Any]:
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Accept": "application/json"}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["X-Vault-Token"] = token
    req = request.Request(
        f"{address.rstrip('/')}/v1/{api_path.lstrip('/')}",
        data=body,
        headers=headers,
        method=method,
    )
    try:
        with request.urlopen(req, timeout=15) as response:
            raw = response.read().decode("utf-8")
    except error.HTTPError as exc:
        if exc.code in (401, 403):
            raise ProvisionError("OpenBao rejected the provisioning identity.") from exc
        raise ProvisionError(
            f"OpenBao provisioning request failed with HTTP {exc.code}."
        ) from exc
    except (error.URLError, TimeoutError, OSError) as exc:
        raise ProvisionError("OpenBao is unavailable.") from exc
    if not raw and allow_empty:
        return {}
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ProvisionError("OpenBao returned malformed JSON.") from exc
    if not isinstance(parsed, dict):
        raise ProvisionError("OpenBao returned an invalid response.")
    return parsed


def require_string(data: Mapping[str, Any], key: str, description: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value:
        raise ProvisionError(f"OpenBao did not return {description}.")
    return value


def provider_policy_text(provider: str) -> str:
    secret_path = str(PROVIDERS[provider]["secret_path"])
    return (
        f'path "{secret_path}" {{\n'
        '  capabilities = ["read"]\n'
        '}\n\n'
        'path "auth/token/revoke-self" {\n'
        '  capabilities = ["update"]\n'
        '}\n'
    )


def _collect_microsoft_graph_values() -> dict[str, str]:
    key_path = Path(
        input("microsoft_graph private key PEM path: ").strip()
    )
    certificate_path = Path(
        input("microsoft_graph certificate PEM path: ").strip()
    )
    try:
        private_key_pem = key_path.read_text(encoding="utf-8").strip()
        certificate_pem = certificate_path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise ProvisionError("Microsoft certificate source file is unavailable.") from exc
    if "PRIVATE KEY" not in private_key_pem:
        raise ProvisionError("Microsoft private key PEM is invalid.")
    if "BEGIN CERTIFICATE" not in certificate_pem:
        raise ProvisionError("Microsoft certificate PEM is invalid.")
    try:
        der = ssl.PEM_cert_to_DER_cert(certificate_pem)
    except ValueError as exc:
        raise ProvisionError("Microsoft certificate PEM could not be parsed.") from exc
    thumbprint = hashlib.sha1(der).hexdigest().upper()
    return {
        "private_key_pem": private_key_pem,
        "certificate_pem": certificate_pem,
        "certificate_thumbprint": thumbprint,
        "generation": f"sha1:{thumbprint}",
    }


def require_secret_value_mutation_allowed(provider: str) -> None:
    """An identity alias cannot change the canonical provider credential."""
    if PROVIDERS[provider].get("shared_secret_provider"):
        raise ProvisionError(
            "SHARED_PROVIDER_SECRET_VALUE_MUTATION_DENIED: use the canonical "
            "credential lifecycle; activate this identity with lifecycle reactivate"
        )


def collect_values(provider: str) -> dict[str, str]:
    require_secret_value_mutation_allowed(provider)
    if provider in {"microsoft_graph", "microsoft_graph_mail",
                    "microsoft_graph_group_read", "microsoft_graph_group_read_preprod", "microsoft_graph_group_write",
                    "microsoft_graph_sharepoint_write", "microsoft_graph_sharepoint"}:
        return _collect_microsoft_graph_values()
    values: dict[str, str] = {}
    spec = PROVIDERS[provider]
    required_fields = set(spec.get("required_fields", spec["fields"]))
    for field in tuple(spec["fields"]):
        if field.endswith("url"):
            value = input(f"{provider} {field}: ").strip()
        elif provider == "constant_contact" and field == "token_key_b64":
            value = getpass.getpass(
                "constant_contact token_key_b64 (blank to generate AES-256 key): "
            ).strip()
            if not value:
                # Generated material never goes to stdout, shell history or a
                # local file. OpenBao is the only persisted copy.
                value = base64.b64encode(os.urandom(32)).decode("ascii")
        else:
            value = getpass.getpass(f"{provider} {field}: ").strip()
        if not value and field in required_fields:
            raise ProvisionError(f"Required provider field is empty: {field}")
        if value:
            values[field] = value
    return values


def credential_permissions(provider: str) -> tuple[int, int, int, int]:
    spec = PROVIDERS[provider]
    return (
        int(spec.get("credential_uid", 0)),
        int(spec.get("credential_gid", 0)),
        int(spec.get("credential_dir_mode", 0o700)),
        int(spec.get("credential_file_mode", 0o600)),
    )


def write_private_file(
    path: Path,
    value: str,
    *,
    uid: int = 0,
    gid: int = 0,
    mode: int = 0o600,
) -> None:
    descriptor = os.open(
        path,
        os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
        mode,
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(value)
            handle.write("\n")
    finally:
        os.chmod(path, mode)
        os.chown(path, uid, gid)


def admin_login(address: str, username: str, password: str) -> str:
    encoded_username = parse.quote(username, safe="")
    response = api_request(
        address,
        f"auth/userpass/login/{encoded_username}",
        method="POST",
        payload={"password": password},
    )
    auth = response.get("auth")
    if not isinstance(auth, Mapping):
        raise ProvisionError("OpenBao userpass login returned an invalid response.")
    return require_string(auth, "client_token", "an administrative token")


def require_isolated_credential_custody(provider: str) -> None:
    """Before pilot provider contact, require an independently provisioned Root path."""
    spec = PROVIDERS[provider]
    if spec.get("environment") != "preproduction":
        return
    root = Path("/opt/jason-preprod/isolated-auth")
    path = Path(spec["credential_dir"])
    if (path not in {root / "openbao" / "microsoft-graph-group-read",
                     root / "openbao" / "autotask-read-only"}):
        raise ProvisionError("Isolated pilot credential path is not exact.")
    for directory in (*reversed(path.parents), path):
        try:
            info = directory.lstat()
        except FileNotFoundError:
            if directory == root or directory in root.parents:
                raise ProvisionError("Isolated Root credential directory must be provisioned first.") from None
            continue
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != 0
                or info.st_gid != 0 or info.st_mode & 0o022):
            raise ProvisionError("Isolated pilot credential directory lacks Root custody.")
        if directory in {root, root.parent, path} and stat.S_IMODE(info.st_mode) != 0o700:
            raise ProvisionError("Isolated pilot credential directory is not private.")


def configure_read_approle(
    *,
    address: str,
    admin_token: str,
    provider: str,
) -> dict[str, object]:
    spec = PROVIDERS[provider]
    policy_name = str(spec["policy_name"])
    role_name = str(spec["role_name"])
    credential_dir = Path(spec["credential_dir"])
    environment = str(spec.get("environment", "production"))
    # The isolated acceptance identity must expire with the one-hour pilot.
    # Production provider lifetimes remain exactly as before.
    isolated = environment == "preproduction"
    require_isolated_credential_custody(provider)
    secret_ttl = "1h" if isolated else "2160h"
    secret_ttl_seconds = 3600 if isolated else 7776000

    api_request(
        address,
        f"sys/policies/acl/{policy_name}",
        method="POST",
        token=admin_token,
        payload={"policy": provider_policy_text(provider)},
        allow_empty=True,
    )
    api_request(
        address,
        f"auth/approle/role/{role_name}",
        method="POST",
        token=admin_token,
        payload={
            "bind_secret_id": True,
            "secret_id_ttl": secret_ttl,
            "secret_id_num_uses": 0,
            "token_policies": [policy_name],
            "token_no_default_policy": True,
            "token_ttl": "5m",
            "token_max_ttl": "5m",
            "token_explicit_max_ttl": "5m",
            "token_num_uses": 2,
            "token_type": "service",
        },
        allow_empty=True,
    )

    if credential_dir.exists():
        role_id_path = credential_dir / "role-id"
        secret_id_path = credential_dir / "secret-id"
        if not role_id_path.is_file() or not secret_id_path.is_file():
            raise ProvisionError(
                "Existing AppRole credential directory is incomplete; use governed rotation."
            )
        return {
            "credential_dir": str(credential_dir),
            "credentials_created": False,
        }

    role_response = api_request(
        address,
        f"auth/approle/role/{role_name}/role-id",
        method="GET",
        token=admin_token,
    )
    role_id = require_string(
        role_response.get("data") or {},
        "role_id",
        "the AppRole RoleID",
    )
    secret_response = api_request(
        address,
        f"auth/approle/role/{role_name}/secret-id",
        method="POST",
        token=admin_token,
        payload={
            "metadata": json.dumps(
                {
                    "connector": str(spec["connector_identity"]),
                    "environment": environment,
                }
            ),
            "ttl": secret_ttl,
            "num_uses": 0,
        },
    )
    secret_data = secret_response.get("data") or {}
    secret_id = require_string(secret_data, "secret_id", "the AppRole SecretID")
    accessor = require_string(
        secret_data,
        "secret_id_accessor",
        "the SecretID accessor",
    )

    credential_uid, credential_gid, directory_mode, file_mode = (
        credential_permissions(provider)
    )
    credential_dir.mkdir(parents=True, exist_ok=False, mode=directory_mode)
    os.chown(credential_dir, credential_uid, credential_gid)
    os.chmod(credential_dir, directory_mode)
    write_private_file(
        credential_dir / "role-id",
        role_id,
        uid=credential_uid,
        gid=credential_gid,
        mode=file_mode,
    )
    write_private_file(
        credential_dir / "secret-id",
        secret_id,
        uid=credential_uid,
        gid=credential_gid,
        mode=file_mode,
    )

    now = datetime.now(timezone.utc)
    metadata = {
        "created_at_utc": now.isoformat(),
        "expires_at_utc": (now + timedelta(seconds=secret_ttl_seconds)).isoformat(),
        "policy": policy_name,
        "role_name": role_name,
        "connector_identity": str(spec["connector_identity"]),
        "environment": environment,
        "rotation_required": True,
        "secret_id_accessor": accessor,
        "secret_id_ttl_seconds": secret_ttl_seconds,
        "service_token_ttl_seconds": 300,
        "service_token_explicit_max_ttl_seconds": 300,
        "service_token_num_uses": 2,
    }
    write_private_file(
        credential_dir / "credential-metadata.json",
        json.dumps(metadata, indent=2, sort_keys=True),
        uid=credential_uid,
        gid=credential_gid,
        mode=file_mode,
    )
    return {
        "credential_dir": str(credential_dir),
        "credentials_created": True,
    }


def write_provider_secret(
    *,
    address: str,
    admin_token: str,
    provider: str,
    values: Mapping[str, str],
) -> None:
    require_secret_value_mutation_allowed(provider)
    spec = PROVIDERS[provider]
    expected = tuple(spec["fields"])
    required = tuple(spec.get("required_fields", expected))
    missing = [field for field in required if not values.get(field)]
    unexpected = sorted(set(values) - set(expected))
    if missing:
        raise ProvisionError("Missing provider fields: " + ", ".join(missing))
    if unexpected:
        raise ProvisionError("Unexpected provider fields: " + ", ".join(unexpected))

    payload: dict[str, object] = {
        "data": {field: values[field] for field in expected if field in values}
    }
    if spec.get("create_only_secret") is True:
        # Dedicated Microsoft Graph identities must be created once,
        # without overwriting existing credential material. In particular,
        # the protected OpenBao KV-v2 mount requires a CAS option.
        payload["options"] = {"cas": 0}
    if provider == "constant_contact":
        # The protected OpenBao KV-v2 mount has cas_required=true. A new
        # Constant Contact OAuth secret must use CAS=0; do not silently
        # overwrite an existing credential or reset its AES-GCM key.
        try:
            decoded = base64.b64decode(values["token_key_b64"], validate=True)
        except (ValueError, KeyError) as exc:
            raise ProvisionError("Constant Contact token key must be valid base64.") from exc
        if len(decoded) != 32:
            raise ProvisionError("Constant Contact token key must decode to 32 bytes.")
        payload["options"] = {"cas": 0}

    api_request(
        address,
        str(spec["secret_path"]),
        method="POST",
        token=admin_token,
        payload=payload,
        allow_empty=True,
    )


def revoke_admin_token(address: str, admin_token: str) -> None:
    api_request(
        address,
        "auth/token/revoke-self",
        method="POST",
        token=admin_token,
        payload={},
        allow_empty=True,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Provision a provider secret and provider-specific read-only OpenBao AppRole "
            "without printing credential values."
        )
    )
    parser.add_argument("provider", choices=sorted(PROVIDERS))
    parser.add_argument("--address", default=DEFAULT_ADDRESS)
    parser.add_argument("--admin-username", default=DEFAULT_ADMIN_USERNAME)
    parser.add_argument("--check-only", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    spec = PROVIDERS[args.provider]
    if args.check_only:
        print(
            json.dumps(
                {
                    "provider": args.provider,
                    "logical_name": spec["logical_name"],
                    "secret_path": spec["secret_path"],
                    "fields": list(spec["fields"]),
                    "required_fields": list(spec.get("required_fields", spec["fields"])),
                    "policy_name": spec["policy_name"],
                    "role_name": spec["role_name"],
                    "credential_dir": str(spec["credential_dir"]),
                    "runtime_authentication": "approle",
                    "shared_secret_provider": spec.get("shared_secret_provider"),
                    "secret_value_mutation_allowed": not bool(spec.get("shared_secret_provider")),
                    "runtime_token_persisted": False,
                    "network_contacted": False,
                    "secret_entered": False,
                    "status": "pass",
                },
                indent=2,
                sort_keys=True,
            )
        )
        return 0

    if os.geteuid() != 0:
        raise SystemExit("DENIED: provisioning must run as root")

    # Reject the legacy create/overwrite workflow before password prompt,
    # admin login, policy edits or provider credential collection.
    try:
        require_secret_value_mutation_allowed(args.provider)
        require_isolated_credential_custody(args.provider)
    except ProvisionError as exc:
        raise SystemExit(f"DENIED: {exc}") from None

    admin_password = getpass.getpass(
        f"OpenBao password for {args.admin_username}: "
    )
    admin_token: str | None = None
    values: dict[str, str] = {}
    try:
        admin_token = admin_login(args.address, args.admin_username, admin_password)
        admin_password = ""
        identity = configure_read_approle(
            address=args.address,
            admin_token=admin_token,
            provider=args.provider,
        )
        values = collect_values(args.provider)
        write_provider_secret(
            address=args.address,
            admin_token=admin_token,
            provider=args.provider,
            values=values,
        )
        values.clear()
        print(
            json.dumps(
                {
                    "provider": args.provider,
                    "logical_name": spec["logical_name"],
                    "secret_path": spec["secret_path"],
                    "credential_dir": identity["credential_dir"],
                    "approle_credentials_created": identity["credentials_created"],
                    "runtime_authentication": "approle",
                    "runtime_token_persisted": False,
                    "secret_values_printed": False,
                    "provider_contacted": False,
                    "status": "pass",
                },
                indent=2,
                sort_keys=True,
            )
        )
        return 0
    except Exception as exc:
        raise SystemExit(f"DENIED: {exc}") from exc
    finally:
        admin_password = ""
        values.clear()
        if admin_token:
            try:
                revoke_admin_token(args.address, admin_token)
                print("[PASS] Temporary administrative token revoked.")
            except ProvisionError:
                print(
                    "[WARN] Temporary administrative token could not be revoked explicitly.",
                    file=os.sys.stderr,
                )


if __name__ == "__main__":
    raise SystemExit(main())