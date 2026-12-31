from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Mapping

from connectors.core.contracts import (
    ConnectorConfigurationError,
    ConnectorContext,
    ConnectorCredentialUnavailableError,
    SecretResolver,
)


class OpenBaoSecretResolutionError(RuntimeError):
    """Safe secret-resolution failure that must not contain secret values."""

    error_code = "OPENBAO_SECRET_RESOLUTION_FAILED"


class OpenBaoAuthenticationError(OpenBaoSecretResolutionError):
    """OpenBao AppRole authentication failed before provider credentials were read."""

    error_code = "OPENBAO_AUTH_FAILED"


class OpenBaoTransportError(OpenBaoSecretResolutionError):
    """OpenBao could not be reached or completed a bounded request."""

    error_code = "OPENBAO_TRANSPORT_FAILURE"


class OpenBaoHttpError(OpenBaoSecretResolutionError):
    """OpenBao returned a bounded HTTP failure without retaining its response body."""

    error_code = "OPENBAO_HTTP_ERROR"

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        if status_code is not None and 100 <= status_code <= 599:
            self.error_code = f"OPENBAO_HTTP_STATUS_{status_code}"


# One existing vendor credential. The read path retains its historical name
# and custody. The write alias is intentionally NOT in DEFAULT_MAPPINGS:
# ordinary read resolvers must not gain a logical write-secret route.
IT_GLUE_VENDOR_KEY_PATH = "secret/data/connectors/it-glue/production/read-only"
IT_GLUE_WRITE_SHARED_MAPPINGS: Mapping[str, str] = {
    "it_glue.readwrite": IT_GLUE_VENDOR_KEY_PATH,
}
IT_GLUE_WRITE_SHARED_FIELDS: Mapping[str, frozenset[str]] = {
    "it_glue.readwrite": frozenset({"api_key"}),
}

# Explicit isolated resolver maps: never merged into DEFAULT_MAPPINGS.
PARTNER_PREPROD_MAPPINGS: Mapping[str, str] = {
    "microsoft_graph.group_read": "secret/data/connectors/microsoft-graph/preproduction/group-read",
    "autotask.readonly": "secret/data/connectors/autotask/preproduction/read-only",
}

DEFAULT_MAPPINGS: Mapping[str, str] = {
    "openai.semantic_intent": (
        "secret/data/providers/openai/production/semantic-intent"
    ),
    "autotask.readonly": (
        "secret/data/connectors/autotask/production/read-only"
    ),
    "autotask.write": (
        "secret/data/connectors/autotask/production/write"
    ),
    "it_glue.readonly": IT_GLUE_VENDOR_KEY_PATH,
    "datto_rmm.readonly": (
        "secret/data/connectors/datto-rmm/production/read-only"
    ),
    "datto_rmm.execution": (
        "secret/data/connectors/datto-rmm/production/execution"
    ),
    "datto_edr.readonly": (
        "secret/data/connectors/datto-edr/production/read-only"
    ),
    "datto_edr.execution": (
        "secret/data/connectors/datto-edr/production/read-only"
    ),
    "aws_ses.sendmail": (
        "secret/data/connectors/aws-ses/production/sendmail"
    ),
    "microsoft_graph.directory_read": (
        "secret/data/connectors/microsoft-graph/production/directory-read"
    ),
    "microsoft_graph.sharepoint_read": (
        "secret/data/connectors/microsoft-graph/production/sharepoint-read"
    ),
    "microsoft_graph.mail_read": (
        "secret/data/connectors/microsoft-graph/production/mail-read"
    ),
    "microsoft_graph.sharepoint_write": (
        "secret/data/connectors/microsoft-graph/production/sharepoint-write"
    ),
    "microsoft_graph.group_read": (
        "secret/data/connectors/microsoft-graph/production/group-read"
    ),
    "microsoft_graph.group_write": (
        "secret/data/connectors/microsoft-graph/production/group-write"
    ),
    "kyocera_kfs.readonly": (
        "secret/data/connectors/kyocera-kfs/production/read-only"
    ),
    "backup_net.readonly": (
        "secret/data/connectors/backup-net/production/read-only"
    ),
    "backup_net.fullaccess": (
        "secret/data/connectors/backup-net/production/full-access"
    ),
    "dnsfilter.readonly": (
        "secret/data/connectors/dnsfilter/production/read-only"
    ),
    "darkwebid.runtime": (
        "secret/data/connectors/darkwebid/production/runtime"
    ),
    "saas_alerts.readonly": (
        "secret/data/connectors/saas-alerts/production/read-only"
    ),
    "vulscan.readonly": (
        "secret/data/connectors/vulscan/production/read-only"
    ),
    "quickbooks.oauth_client": (
        "secret/data/connectors/quickbooks/development/oauth-client"
    ),
    "quickbooks.production.oauth_client": (
        "secret/data/connectors/quickbooks/production/oauth-client"
    ),
    "constant_contact.oauth_client": (
        "secret/data/connectors/constant-contact/production/oauth-client"
    ),
}

DEFAULT_FIELDS: Mapping[str, frozenset[str]] = {
    "openai.semantic_intent": frozenset({"api_key"}),
    "autotask.readonly": frozenset({"username", "secret", "integration_code"}),
    "autotask.write": frozenset({"username", "secret", "integration_code"}),
    "it_glue.readonly": frozenset({"api_key"}),
    "datto_rmm.readonly": frozenset({"api_url", "api_key", "api_secret"}),
    "datto_rmm.execution": frozenset({"api_url", "api_key", "api_secret"}),
    "datto_edr.readonly": frozenset({"api_url", "api_token"}),
    "datto_edr.execution": frozenset({"api_url", "api_token"}),
    "aws_ses.sendmail": frozenset({"access_key_id", "secret_access_key"}),
    "microsoft_graph.directory_read": frozenset(
        {
            "private_key_pem",
            "certificate_pem",
            "certificate_thumbprint",
            "generation",
        }
    ),
    "microsoft_graph.sharepoint_write": frozenset(
        {
            "private_key_pem",
            "certificate_pem",
            "certificate_thumbprint",
            "generation",
        }
    ),
    "microsoft_graph.sharepoint_read": frozenset(
        {
            "private_key_pem",
            "certificate_pem",
            "certificate_thumbprint",
            "generation",
        }
    ),
    "microsoft_graph.mail_read": frozenset(
        {
            "private_key_pem",
            "certificate_pem",
            "certificate_thumbprint",
            "generation",
        }
    ),
    "microsoft_graph.group_read": frozenset(
        {
            "private_key_pem",
            "certificate_pem",
            "certificate_thumbprint",
            "generation",
        }
    ),
    "microsoft_graph.group_write": frozenset(
        {
            "private_key_pem",
            "certificate_pem",
            "certificate_thumbprint",
            "generation",
        }
    ),
    "kyocera_kfs.readonly": frozenset(
        {
            "api_url",
            "request_from",
            "request_to",
            "authorization",
            "kfs_username",
            "kfs_password",
        }
    ),
    "backup_net.readonly": frozenset({"client_id", "client_secret"}),
    "backup_net.fullaccess": frozenset({"client_id", "client_secret"}),
    "dnsfilter.readonly": frozenset({"api_key"}),
    "darkwebid.runtime": frozenset({"username", "password"}),
    "saas_alerts.readonly": frozenset({"api_key", "partner_id"}),
    "vulscan.readonly": frozenset({"api_key"}),
    "quickbooks.oauth_client": frozenset({"client_id", "client_secret"}),
    "quickbooks.production.oauth_client": frozenset({"client_id", "client_secret", "token_key_b64"}),
    "constant_contact.oauth_client": frozenset({"client_id", "client_secret", "token_key_b64"}),
}


class OpenBaoSecretResolver(SecretResolver):
    def __init__(
        self,
        *,
        base_url: str,
        role_id_path: Path,
        secret_id_path: Path,
        mappings: Mapping[str, str] | None = None,
        allowed_fields: Mapping[str, frozenset[str]] | None = None,
        opener: Callable[..., object] = urllib.request.urlopen,
        timeout_seconds: float = 10.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._role_id_path = role_id_path
        self._secret_id_path = secret_id_path
        self._mappings = dict(mappings or DEFAULT_MAPPINGS)
        self._allowed_fields = dict(allowed_fields or DEFAULT_FIELDS)
        self._opener = opener
        self._timeout_seconds = timeout_seconds

    @property
    def role_id_path(self) -> Path:
        """Return only the bootstrap file location, never its protected value."""

        return self._role_id_path

    @property
    def secret_id_path(self) -> Path:
        """Return only the bootstrap file location, never its protected value."""

        return self._secret_id_path

    def with_credential_paths(
        self,
        *,
        role_id_path: Path,
        secret_id_path: Path,
    ) -> "OpenBaoSecretResolver":
        """Clone resolver policy/transport settings with another AppRole identity.

        This copies configuration only. It does not read either bootstrap file,
        authenticate to OpenBao, contact a provider, or expose a credential value.
        """

        return OpenBaoSecretResolver(
            base_url=self._base_url,
            role_id_path=role_id_path,
            secret_id_path=secret_id_path,
            mappings=self._mappings,
            allowed_fields=self._allowed_fields,
            opener=self._opener,
            timeout_seconds=self._timeout_seconds,
        )

    def resolve(
        self,
        logical_name: str,
        context: ConnectorContext,
    ) -> Mapping[str, str]:
        if not context.correlation_id.strip():
            raise OpenBaoSecretResolutionError(
                "A correlation ID is required for secret resolution."
            )

        provider_path = self._mappings.get(logical_name)
        if provider_path is None:
            raise OpenBaoSecretResolutionError(
                f"Logical secret {logical_name!r} is not configured."
            )

        required_fields = self._allowed_fields.get(logical_name)
        if not required_fields:
            raise ConnectorConfigurationError(
                f"No approved field contract exists for {logical_name!r}."
            )

        role_id = self._read_credential_file(self._role_id_path, "RoleID")
        secret_id = self._read_credential_file(self._secret_id_path, "SecretID")
        token = self._login_approle(role_id=role_id, secret_id=secret_id)

        try:
            secret_data = self._read_kv_v2(provider_path=provider_path, token=token)
        finally:
            self._revoke_token(token)

        missing = sorted(required_fields.difference(secret_data))
        if missing:
            raise OpenBaoSecretResolutionError(
                "Resolved secret is missing required fields: " + ", ".join(missing)
            )

        return {field: str(secret_data[field]) for field in sorted(required_fields)}

    @staticmethod
    def _read_credential_file(path: Path, label: str) -> str:
        try:
            value = path.read_text(encoding="utf-8").strip()
        except OSError as error:
            raise ConnectorCredentialUnavailableError(
                f"{label} file is unavailable."
            ) from error

        if not value:
            raise ConnectorCredentialUnavailableError(f"{label} file is empty.")
        return value

    def _login_approle(self, *, role_id: str, secret_id: str) -> str:
        try:
            response = self._request_json(
                path="v1/auth/approle/login",
                method="POST",
                payload={"role_id": role_id, "secret_id": secret_id},
            )
        except OpenBaoHttpError as error:
            raise OpenBaoAuthenticationError(
                "OpenBao AppRole authentication failed."
            ) from error

        try:
            token = response["auth"]["client_token"]
        except (KeyError, TypeError) as error:
            raise OpenBaoAuthenticationError(
                "OpenBao AppRole authentication returned an invalid response."
            ) from error

        if not isinstance(token, str) or not token:
            raise OpenBaoAuthenticationError(
                "OpenBao AppRole authentication did not return a token."
            )
        return token

    def _revoke_token(self, token: str) -> None:
        self._request_json(
            path="v1/auth/token/revoke-self",
            method="POST",
            token=token,
            allow_empty=True,
        )

    def _read_kv_v2(
        self,
        *,
        provider_path: str,
        token: str,
    ) -> Mapping[str, object]:
        response = self._request_json(
            path=f"v1/{provider_path.lstrip('/')}",
            method="GET",
            token=token,
        )
        try:
            values = response["data"]["data"]
        except (KeyError, TypeError) as error:
            raise OpenBaoSecretResolutionError(
                "OpenBao returned an invalid KV v2 response."
            ) from error
        if not isinstance(values, Mapping):
            raise OpenBaoSecretResolutionError("OpenBao returned invalid secret data.")
        return values

    def _request_json(
        self,
        *,
        path: str,
        method: str,
        payload: Mapping[str, object] | None = None,
        token: str | None = None,
        allow_empty: bool = False,
    ) -> Mapping[str, object]:
        body = None if payload is None else json.dumps(payload).encode("utf-8")
        headers = {"Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if token:
            headers["X-Vault-Token"] = token
        request = urllib.request.Request(
            f"{self._base_url}/{path.lstrip('/')}",
            data=body,
            headers=headers,
            method=method,
        )
        try:
            with self._opener(request, timeout=self._timeout_seconds) as response:
                raw = response.read()
        except urllib.error.HTTPError as error:
            raise OpenBaoHttpError(
                "OpenBao returned an HTTP error.",
                status_code=int(error.code),
            ) from error
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise OpenBaoTransportError(
                "OpenBao secret resolution transport failed."
            ) from error
        if not raw:
            if allow_empty:
                return {}
            raise OpenBaoSecretResolutionError("OpenBao returned an empty response.")
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise OpenBaoSecretResolutionError(
                "OpenBao returned malformed JSON."
            ) from error
        if not isinstance(parsed, Mapping):
            raise OpenBaoSecretResolutionError(
                "OpenBao returned an invalid response."
            )
        return parsed


def partner_preprod_secret_resolver(*, base_url: str, logical_name: str, opener=None) -> OpenBaoSecretResolver:
    """Explicit two-profile isolated resolver; no default production mapping."""
    projections = {
        "microsoft_graph.group_read": "microsoft-group-read",
        "autotask.readonly": "autotask-read-only",
    }
    if logical_name not in projections:
        raise OpenBaoSecretResolutionError("Unsupported isolated partner credential profile.")
    directory = Path("/run/jason-preprod-secrets/openbao") / projections[logical_name]
    # Neither ambient proxy settings nor a redirect may move the isolated
    # Graph AppRole or its token away from the reviewed endpoint.
    if opener is not None and logical_name != "microsoft_graph.group_read":
        raise OpenBaoSecretResolutionError("Unsupported isolated partner transport.")
    if opener is None:
        opener = urllib.request.urlopen
        if logical_name == "microsoft_graph.group_read":
            from .http_transport import _NoRedirect
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect).open
    return OpenBaoSecretResolver(
        base_url=base_url,
        opener=opener,
        role_id_path=directory / "role_id",
        secret_id_path=directory / "secret_id",
        mappings={logical_name: PARTNER_PREPROD_MAPPINGS[logical_name]},
        allowed_fields={logical_name: DEFAULT_FIELDS[logical_name]},
    )
