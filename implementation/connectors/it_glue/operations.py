from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping


@dataclass(frozen=True)
class OperationDefinition:
    method: str
    path_template: str
    path_arguments: tuple[str, ...] = ()
    parameter_mappings: Mapping[str, str] | None = None
    optional_parameters: frozenset[str] = frozenset()
    static_parameters: Mapping[str, Any] | None = None


APPROVED_IT_GLUE_ENTITIES: Mapping[str, str] = {
    "Organizations": "organizations",
    "Configurations": "configurations",
    "FlexibleAssets": "flexible_assets",
    "FlexibleAssetTypes": "flexible_asset_types",
    "Contacts": "contacts",
    "Locations": "locations",
}


IT_GLUE_OPERATIONS: Mapping[str, OperationDefinition] = {
    "it_glue.entity.get": OperationDefinition(
        method="GET",
        path_template="/{entity_path}/{entity_id}",
        path_arguments=("entity_path", "entity_id"),
    ),
    "it_glue.entity.query": OperationDefinition(
        method="GET",
        path_template="/{entity_path}",
        path_arguments=("entity_path",),
    ),
    # Internal building blocks for a future requester access check. They are not
    # registered as public Jason capabilities and do not grant document access.
    "it_glue.user.search": OperationDefinition(
        method="GET", path_template="/users",
        parameter_mappings={"email": "filter[email]"},
    ),
    "it_glue.user.document_authorization.get": OperationDefinition(
        method="GET", path_template="/users/{user_id}",
        path_arguments=("user_id",),
        static_parameters={"check_authorization": "Document"},
    ),
    "it_glue.group.membership.get": OperationDefinition(
        method="GET", path_template="/groups/{group_id}",
        path_arguments=("group_id",),
        static_parameters={"include": "users,organizations,resource_type_restrictions"},
    ),
    "it_glue.organization.get": OperationDefinition(
        method="GET",
        path_template="/organizations/{organization_id}",
        path_arguments=("organization_id",),
    ),
    "it_glue.configuration.search": OperationDefinition(
        method="GET",
        path_template="/configurations",
        parameter_mappings={
            "organization_id": "filter[organization_id]",
            "name": "filter[name]",
        },
        optional_parameters=frozenset({"name"}),
    ),
    "it_glue.flexible_asset.search": OperationDefinition(
        method="GET",
        path_template="/flexible_assets",
        parameter_mappings={
            "organization_id": "filter[organization_id]",
            "flexible_asset_type_id": (
                "filter[flexible_asset_type_id]"
            ),
        },
        optional_parameters=frozenset(
            {"flexible_asset_type_id"}
        ),
    ),
    "it_glue.document.search": OperationDefinition(
        method="GET",
        path_template="/organizations/{organization_id}/relationships/documents",
        path_arguments=("organization_id",),
    ),
    "it_glue.document.get": OperationDefinition(
        method="GET",
        path_template="/documents/{document_id}",
        path_arguments=("document_id",),
    ),
    "it_glue.document.attachment.search": OperationDefinition(
        method="GET",
        path_template="/documents/{document_id}/relationships/attachments",
        path_arguments=("document_id",),
    ),
    "it_glue.document.attachment.get": OperationDefinition(
        method="GET",
        path_template="/documents/{document_id}/relationships/attachments/{attachment_id}",
        path_arguments=("document_id", "attachment_id"),
    ),
    "it_glue.document.attachment.content.get": OperationDefinition(
        method="GET",
        path_template="/documents/{document_id}/relationships/attachments/{attachment_id}",
        path_arguments=("document_id", "attachment_id"),
    ),
    "it_glue.relationships.list": OperationDefinition(
        method="GET",
        path_template="/relationships",
        parameter_mappings={
            "resource_type": "filter[resource_type]",
            "resource_id": "filter[resource_id]",
        },
    ),
}


def resolve_operation(
    capability: str,
    arguments: Mapping[str, Any],
) -> tuple[str, str, Mapping[str, Any] | None]:
    if capability == "it_glue.user.search":
        email = arguments.get("email")
        if not isinstance(email, str) or not email.strip() or "@" not in email:
            raise ValueError("A valid requester email is required")
    if capability == "it_glue.group.membership.get":
        group_id = arguments.get("group_id")
        if isinstance(group_id, bool) or not str(group_id).isdigit() or int(group_id) < 1:
            raise ValueError("A valid IT Glue group ID is required")
    if capability == "it_glue.user.document_authorization.get":
        user_id = arguments.get("user_id")
        if isinstance(user_id, bool) or not str(user_id).isdigit() or int(user_id) < 1:
            raise ValueError("A valid IT Glue user ID is required")

    definition = IT_GLUE_OPERATIONS.get(capability)

    if definition is None:
        raise ValueError(
            f"Unsupported capability: {capability}"
        )

    path_values: dict[str, str | int] = {}

    for argument_name in definition.path_arguments:
        if argument_name == "entity_path":
            entity = arguments.get("entity")

            if not isinstance(entity, str):
                raise ValueError(
                    "Required argument is missing: entity"
                )

            entity_path = APPROVED_IT_GLUE_ENTITIES.get(
                entity
            )

            if entity_path is None:
                raise ValueError(
                    f"IT Glue entity is not approved: {entity!r}"
                )

            path_values[argument_name] = entity_path
            continue

        if argument_name not in arguments:
            raise ValueError(
                f"Required argument is missing: {argument_name}"
            )

        try:
            path_values[argument_name] = int(
                arguments[argument_name]
            )
        except (TypeError, ValueError) as error:
            raise ValueError(
                f"Argument must be an integer: {argument_name}"
            ) from error

    path = definition.path_template.format(
        **path_values
    )

    params: dict[str, Any] = dict(definition.static_parameters or {})

    for argument_name, provider_name in (
        definition.parameter_mappings or {}
    ).items():
        if argument_name not in arguments:
            if argument_name in definition.optional_parameters:
                continue

            raise ValueError(
                f"Required argument is missing: {argument_name}"
            )

        value = arguments[argument_name]

        if value is None:
            if argument_name in definition.optional_parameters:
                continue

            raise ValueError(
                f"Required argument is missing: {argument_name}"
            )

        params[provider_name] = value

    if capability in {
        "it_glue.entity.query",
        "it_glue.document.search",
    }:
        filters = arguments.get("filters", {})

        if not isinstance(filters, Mapping):
            raise ValueError(
                "IT Glue query filters must be a mapping."
            )

        for field_name, value in filters.items():
            if (
                not isinstance(field_name, str)
                or not field_name.strip()
            ):
                raise ValueError(
                    "IT Glue query filter names must be "
                    "non-empty strings."
                )

            # IT Glue distinguishes an omitted document filter from the literal
            # string "null"; the shared HTTP transport drops Python None values.
            if (capability == "it_glue.document.search" and value is None
                    and field_name in {"document_folder_id", "document_id"}):
                value = "null"
            params[f"filter[{field_name}]"] = value

        page_number = arguments.get("page_number")
        if page_number is not None:
            try:
                page_number = int(page_number)
            except (TypeError, ValueError) as error:
                raise ValueError(
                    "page_number must be an integer."
                ) from error

            if page_number < 1:
                raise ValueError(
                    "page_number must be at least 1."
                )

            params["page[number]"] = page_number

        page_size = arguments.get("page_size")
        if page_size is not None:
            try:
                page_size = int(page_size)
            except (TypeError, ValueError) as error:
                raise ValueError(
                    "page_size must be an integer."
                ) from error

            if not 1 <= page_size <= 1000:
                raise ValueError(
                    "page_size must be between 1 and 1000."
                )

            params["page[size]"] = page_size

    return (
        definition.method,
        path,
        params or None,
    )
