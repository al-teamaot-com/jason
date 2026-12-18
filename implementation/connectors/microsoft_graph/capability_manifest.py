from __future__ import annotations

from orchestrator.integration_broker import (
    IntegrationManifest,
    IntegrationOperation,
    OperationKind,
    ResourceDefinition,
    ResourceObservation,
    SelectorDefinition,
)
from orchestrator.provider_read_capability_catalog import (
    IDENTITY_USER_READ,
    IDENTITY_AUTHENTICATION_METHODS_READ,
    IDENTITY_CONDITIONAL_ACCESS_SEARCH,
    IDENTITY_DIRECTORY_ROLE_SEARCH,
    IDENTITY_DIRECTORY_ROLE_MEMBERS_SEARCH,
    IDENTITY_USER_SEARCH,
    COMMUNICATION_MAIL_MESSAGE_SEARCH,
    COMMUNICATION_MAIL_MESSAGE_READ,
    COMMUNICATION_MAIL_ATTACHMENT_SEARCH,
    COMMUNICATION_MAIL_ATTACHMENT_HASH_READ,
    COMMUNICATION_MAIL_ATTACHMENT_DOCUMENT_FACTS_READ,
    MICROSOFT_GRAPH_PROVIDER,
)


def build_microsoft_graph_manifest() -> IntegrationManifest:
    selectors = (
        SelectorDefinition("email", "Exact Microsoft Entra mail address selector."),
        SelectorDefinition("user_principal_name", "Exact Microsoft Entra user principal name selector."),
        SelectorDefinition("display_name", "Exact Microsoft Entra display name selector; ambiguity is preserved."),
        SelectorDefinition(
            "page_size",
            "Maximum Entra users returned by one exact search; bounded to 1-25.",
        ),
        SelectorDefinition(
            "resource_id",
            "Durable Microsoft Entra object identifier.",
            verified_identity_required=True,
        ),
    )

    return IntegrationManifest(
        integration_id="microsoft_graph_directory",
        display_name="Microsoft Entra Directory",
        manifest_version="1.0",
        provider_id=MICROSOFT_GRAPH_PROVIDER,
        resources=(
            ResourceDefinition(
                resource_type="identity_authentication_methods", description="Registered authentication method types for one exact Entra user.", selectors=selectors,
                operations=(IntegrationOperation(operation_id="identity.authentication.methods.read",kind=OperationKind.READ,capability_name=IDENTITY_AUTHENTICATION_METHODS_READ,description="Read authentication method types for one user.",read_only=True,selector_names=("resource_id",)),),
                observations=(ResourceObservation("authentication_posture","Registered authentication method types; no secret method material."),), relationships=("authentication methods -> identity user",),
            ),
            ResourceDefinition(
                resource_type="identity_conditional_access", description="Microsoft Entra Conditional Access policy posture.", selectors=selectors,
                operations=(IntegrationOperation(operation_id="identity.conditional.access.search",kind=OperationKind.SEARCH,capability_name=IDENTITY_CONDITIONAL_ACCESS_SEARCH,description="Read bounded Conditional Access policies.",read_only=True,selector_names=("page_size",),collection_supported=True),),
                observations=(ResourceObservation("security_posture","Policy state, conditions, grant controls, and session controls."),), relationships=(),
            ),
            ResourceDefinition(
                resource_type="identity_directory_role", description="Activated Microsoft Entra directory roles and exact role membership.", selectors=selectors,
                operations=(IntegrationOperation(operation_id="identity.directory.role.search",kind=OperationKind.SEARCH,capability_name=IDENTITY_DIRECTORY_ROLE_SEARCH,description="Read activated directory roles.",read_only=True,selector_names=("page_size",),collection_supported=True),),
                observations=(ResourceObservation("privileged_access","Activated directory role identity."),), relationships=("directory role -> members",),
            ),
            ResourceDefinition(
                resource_type="communication_mail_message",
                description="Read-only operational evidence from one explicitly approved Microsoft 365 mailbox.",
                selectors=(
                    SelectorDefinition("mailbox", "Exact approved mailbox address."),
                    SelectorDefinition("sender", "Optional exact sender address."),
                    SelectorDefinition("received_after", "Optional lower received-time bound."),
                    SelectorDefinition("received_before", "Optional upper received-time bound."),
                    SelectorDefinition("message_id", "Durable Microsoft Graph message identifier.", verified_identity_required=True),
                    SelectorDefinition("page_size", "Maximum bounded records."),
                    SelectorDefinition("search_text", "Optional full-text query over sender, subject, and body."),
                    SelectorDefinition("page_cursor", "Provider continuation restricted to the same approved mailbox and original query."),
                    SelectorDefinition("attachment_id", "Exact attachment ID on an approved mailbox message.", verified_identity_required=True),
                    SelectorDefinition("max_bytes", "Maximum bounded embedded attachment size for hash-only read."),
                ),
                operations=(
                    IntegrationOperation(operation_id="communication.mail.message.search",kind=OperationKind.SEARCH,capability_name=COMMUNICATION_MAIL_MESSAGE_SEARCH,description="Search indexed sender, subject, and message-body content with governed continuation.",read_only=True,selector_names=("mailbox","sender","received_after","received_before","page_size","search_text","page_cursor"),collection_supported=True),
                    IntegrationOperation(operation_id="communication.mail.message.read",kind=OperationKind.READ,capability_name=COMMUNICATION_MAIL_MESSAGE_READ,description="Read one exact approved mailbox message.",read_only=True,selector_names=("mailbox","message_id")),
                    IntegrationOperation(operation_id="communication.mail.attachment.search",kind=OperationKind.SEARCH,capability_name=COMMUNICATION_MAIL_ATTACHMENT_SEARCH,description="Read attachment metadata without attachment content.",read_only=True,selector_names=("mailbox","message_id","page_size"),collection_supported=True),
                    IntegrationOperation(operation_id="communication.mail.attachment.document.facts.read",kind=OperationKind.READ,capability_name=COMMUNICATION_MAIL_ATTACHMENT_DOCUMENT_FACTS_READ,description="Return only bounded document identity facts from approved business intake.",read_only=True,selector_names=("mailbox","message_id","attachment_id")),
                    IntegrationOperation(operation_id="communication.mail.attachment.hash.read",kind=OperationKind.READ,capability_name=COMMUNICATION_MAIL_ATTACHMENT_HASH_READ,description="Compute one bounded embedded attachment SHA-256 without returning content.",read_only=True,selector_names=("mailbox","message_id","attachment_id","max_bytes")),
                ),
                observations=(ResourceObservation("mail_evidence","Subject, sender, timestamps, body for exact read, and attachment metadata."),),
                relationships=("mail message -> procurement evidence",),
            ),
            ResourceDefinition(
                resource_type="identity_user",
                description=(
                    "Microsoft Entra user records in the requester's already-bound and "
                    "validated Microsoft tenant."
                ),
                selectors=selectors,
                operations=(
                    IntegrationOperation(
                        operation_id="identity.user.search",
                        kind=OperationKind.SEARCH,
                        capability_name=IDENTITY_USER_SEARCH,
                        description="Search Microsoft Entra users by one exact bounded selector.",
                        read_only=True,
                        selector_names=(
                            "email",
                            "user_principal_name",
                            "display_name",
                            "page_size",
                        ),
                        collection_supported=True,
                    ),
                    IntegrationOperation(
                        operation_id="identity.user.read",
                        kind=OperationKind.READ,
                        capability_name=IDENTITY_USER_READ,
                        description="Read one Microsoft Entra user by verified object identifier.",
                        read_only=True,
                        selector_names=("resource_id",),
                    ),
                ),
                observations=(
                    ResourceObservation(
                        "identity",
                        "Object id, display name, mail, and user principal name.",
                    ),
                    ResourceObservation(
                        "account_state",
                        "Microsoft Entra account-enabled state.",
                    ),
                ),
                relationships=(),
            ),
        ),
        metadata={
            "mode": "read_only",
            "credential_surface": "internal_openbao_only",
            "tenant_selection": "trusted_microsoft_identity_binding_only",
            "permission_profile": "directory-read",
        },
    )
