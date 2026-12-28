from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from connectors.core.http_transport import UrlLibJsonHttpTransport
from connectors.core.openbao_secrets import OpenBaoSecretResolver, partner_preprod_secret_resolver
from connectors.microsoft_graph.openbao_credentials import OpenBaoMicrosoftCredentialSource
from connectors.microsoft_graph.tenant_tokens import GovernedTenantApplicationTokenProvider
from connectors.microsoft_graph.token import MsalCertificateTokenProvider, default_msal_application_factory
from connectors.microsoft_graph.user_directory import MicrosoftGraphUserDirectoryReader
from connectors.microsoft_graph.group_reader import MicrosoftGraphGroupReader
from connectors.microsoft_graph.group_executor import READ_PROVIDER, READ_PROFILE
from kernel.client_boundaries import SQLiteClientBoundaryRepository, SQLiteClientBoundaryStore


@dataclass(frozen=True, slots=True)
class MicrosoftDirectoryRuntime:
    store: SQLiteClientBoundaryStore
    directory: MicrosoftGraphUserDirectoryReader
    owner_groups: MicrosoftGraphGroupReader | None = None


def build_microsoft_directory_runtime(
    *,
    boundary_db: Path,
    openbao_url: str,
    role_id_path: Path,
    secret_id_path: Path,
    transport: UrlLibJsonHttpTransport,
) -> MicrosoftDirectoryRuntime:
    """Compose Microsoft identity enrichment through governed Jason primitives.

    The runtime holds only durable non-secret boundary metadata. Certificate material is
    resolved from OpenBao through the dedicated AppRole when an application token is
    actually required. There is no environment, filesystem-certificate, or transport-
    supplied email fallback in this composition.
    """

    store = SQLiteClientBoundaryStore(boundary_db)
    boundaries = SQLiteClientBoundaryRepository(store)
    secrets = OpenBaoSecretResolver(
        base_url=openbao_url,
        role_id_path=role_id_path,
        secret_id_path=secret_id_path,
    )
    credentials = OpenBaoMicrosoftCredentialSource(secrets=secrets)
    # The existing validated AOT tenant boundary is directory-read. The
    # broader identity-investigation-read profile is a *separate*, currently
    # unconsented integration and cannot replace basic Teams identity lookup.
    # This shared identity enrichment must use the approved narrow profile.
    application_tokens = MsalCertificateTokenProvider(
        boundaries=boundaries,
        credentials=credentials,
        application_factory=default_msal_application_factory,
        logical_secret="microsoft_graph.directory_read",
        provider_name="microsoft_graph",
        profile_name="directory-read",
    )
    tenant_tokens = GovernedTenantApplicationTokenProvider(
        boundaries=boundaries,
        tokens=application_tokens,
        provider_name="microsoft_graph",
        profile_name="directory-read",
    )
    directory = MicrosoftGraphUserDirectoryReader(
        tokens=tenant_tokens,
        transport=transport,
    )
    # Reuse the existing independently consented Microsoft Graph group-read
    # profile and OpenBao role. Constructing the reader is inert: no token is
    # requested until the verified Owner policy requires a membership read.
    group_tokens = MsalCertificateTokenProvider(
        boundaries=boundaries,
        credentials=group_read_credentials(openbao_url),
        application_factory=default_msal_application_factory,
        logical_secret="microsoft_graph.group_read",
        provider_name=READ_PROVIDER, profile_name=READ_PROFILE,
    )
    scoped_group_tokens = GovernedTenantApplicationTokenProvider(
        boundaries=boundaries, tokens=group_tokens,
        provider_name=READ_PROVIDER, profile_name=READ_PROFILE,
    )
    owner_groups = MicrosoftGraphGroupReader(
        tokens=scoped_group_tokens, transport=transport,
        users=MicrosoftGraphUserDirectoryReader(
            tokens=scoped_group_tokens, transport=transport,
        ),
    )
    return MicrosoftDirectoryRuntime(
        store=store, directory=directory, owner_groups=owner_groups,
    )


def group_read_credentials(
    openbao_url: str, *, isolated_preproduction: bool = False,
) -> OpenBaoMicrosoftCredentialSource:
    if isolated_preproduction:
        return OpenBaoMicrosoftCredentialSource(secrets=partner_preprod_secret_resolver(
            base_url=openbao_url, logical_name="microsoft_graph.group_read",
        ))
    group_secrets = OpenBaoSecretResolver(
        base_url=openbao_url,
        role_id_path=Path("/run/jason-secrets/openbao/microsoft-group-read/role_id"),
        secret_id_path=Path("/run/jason-secrets/openbao/microsoft-group-read/secret_id"),
    )
    return OpenBaoMicrosoftCredentialSource(secrets=group_secrets)
