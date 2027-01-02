from __future__ import annotations

import pytest

from connectors.it_glue.operations import (
    IT_GLUE_OPERATIONS,
    resolve_operation,
)


@pytest.mark.parametrize(
    (
        "capability",
        "arguments",
        "expected_path",
        "expected_params",
    ),
    [
        (
            "it_glue.organization.get",
            {"organization_id": "42"},
            "/organizations/42",
            None,
        ),
        (
            "it_glue.configuration.search",
            {
                "organization_id": 42,
                "name": "Firewall",
            },
            "/configurations",
            {
                "filter[organization_id]": 42,
                "filter[name]": "Firewall",
            },
        ),
        (
            "it_glue.configuration.search",
            {"organization_id": 42},
            "/configurations",
            {
                "filter[organization_id]": 42,
            },
        ),
        (
            "it_glue.flexible_asset.search",
            {
                "organization_id": 42,
                "flexible_asset_type_id": 9,
            },
            "/flexible_assets",
            {
                "filter[organization_id]": 42,
                "filter[flexible_asset_type_id]": 9,
            },
        ),
        (
            "it_glue.document.search",
            {
                "organization_id": 42,
                "filters": {"document_folder_id": None},
                "page_number": 2,
                "page_size": 25,
            },
            "/organizations/42/relationships/documents",
            {
                "filter[document_folder_id]": "null",
                "page[number]": 2,
                "page[size]": 25,
            },
        ),
        (
            "it_glue.document.get",
            {"document_id": 73},
            "/documents/73",
            None,
        ),
        (
            "it_glue.relationships.list",
            {
                "resource_type": "Configuration",
                "resource_id": 88,
            },
            "/relationships",
            {
                "filter[resource_type]": "Configuration",
                "filter[resource_id]": 88,
            },
        ),
    ],
)
def test_resolves_registered_operation(
    capability,
    arguments,
    expected_path,
    expected_params,
) -> None:
    method, path, params = resolve_operation(
        capability,
        arguments,
    )

    assert method == "GET"
    assert path == expected_path
    assert params == expected_params


def test_document_get_does_not_claim_unsupported_acl_include_contract() -> None:
    method, path, params = resolve_operation(
        "it_glue.document.get",
        {"document_id": 73},
    )

    assert method == "GET"
    assert path == "/documents/73"
    assert params is None


def test_registry_matches_connector_capabilities() -> None:
    assert set(IT_GLUE_OPERATIONS) == {
        "it_glue.entity.get",
        "it_glue.entity.query",
        "it_glue.user.search",
        "it_glue.user.document_authorization.get",
        "it_glue.group.membership.get",
        "it_glue.organization.get",
        "it_glue.configuration.search",
        "it_glue.flexible_asset.search",
        "it_glue.document.search",
        "it_glue.document.get",
        "it_glue.document.attachment.search",
        "it_glue.document.attachment.get",
        "it_glue.document.attachment.content.get",
        "it_glue.relationships.list",
    }


def test_rejects_unknown_operation() -> None:
    with pytest.raises(
        ValueError,
        match="Unsupported capability",
    ):
        resolve_operation(
            "it_glue.password.delete",
            {},
        )


def test_rejects_missing_path_argument() -> None:
    with pytest.raises(
        ValueError,
        match="organization_id",
    ):
        resolve_operation(
            "it_glue.organization.get",
            {},
        )


def test_rejects_invalid_path_argument() -> None:
    with pytest.raises(
        ValueError,
        match="must be an integer",
    ):
        resolve_operation(
            "it_glue.document.get",
            {"document_id": "not-a-number"},
        )


def test_rejects_missing_required_query_argument() -> None:
    with pytest.raises(
        ValueError,
        match="organization_id",
    ):
        resolve_operation(
            "it_glue.configuration.search",
            {},
        )


def test_rejects_missing_relationship_resource_type() -> None:
    with pytest.raises(
        ValueError,
        match="resource_type",
    ):
        resolve_operation(
            "it_glue.relationships.list",
            {"resource_id": 88},
        )


@pytest.mark.parametrize(
    (
        "capability",
        "arguments",
        "expected_path",
        "expected_params",
    ),
    [
        (
            "it_glue.entity.get",
            {
                "entity": "Organizations",
                "entity_id": "42",
            },
            "/organizations/42",
            None,
        ),
        (
            "it_glue.entity.query",
            {
                "entity": "Configurations",
                "filters": {
                    "organization_id": 42,
                    "name": "Firewall",
                },
            },
            "/configurations",
            {
                "filter[organization_id]": 42,
                "filter[name]": "Firewall",
            },
        ),
        (
            "it_glue.entity.query",
            {
                "entity": "FlexibleAssets",
                "filters": {
                    "organization_id": 42,
                },
                "page_number": 2,
                "page_size": 100,
            },
            "/flexible_assets",
            {
                "filter[organization_id]": 42,
                "page[number]": 2,
                "page[size]": 100,
            },
        ),
        (
            "it_glue.entity.query",
            {
                "entity": "Contacts",
            },
            "/contacts",
            None,
        ),
    ],
)
def test_resolves_generic_entity_operation(
    capability,
    arguments,
    expected_path,
    expected_params,
) -> None:
    method, path, params = resolve_operation(
        capability,
        arguments,
    )

    assert method == "GET"
    assert path == expected_path
    assert params == expected_params


def test_rejects_unapproved_generic_entity() -> None:
    with pytest.raises(
        ValueError,
        match="not approved",
    ):
        resolve_operation(
            "it_glue.entity.query",
            {
                "entity": "Passwords",
            },
        )


def test_generic_get_requires_numeric_entity_id() -> None:
    with pytest.raises(
        ValueError,
        match="must be an integer",
    ):
        resolve_operation(
            "it_glue.entity.get",
            {
                "entity": "Organizations",
                "entity_id": "not-an-id",
            },
        )


def test_generic_query_rejects_non_mapping_filters() -> None:
    with pytest.raises(
        ValueError,
        match="filters must be a mapping",
    ):
        resolve_operation(
            "it_glue.entity.query",
            {
                "entity": "Configurations",
                "filters": "organization_id=42",
            },
        )


def test_generic_query_rejects_empty_filter_name() -> None:
    with pytest.raises(
        ValueError,
        match="filter names",
    ):
        resolve_operation(
            "it_glue.entity.query",
            {
                "entity": "Configurations",
                "filters": {
                    "": 42,
                },
            },
        )


@pytest.mark.parametrize(
    "page_size",
    [
        0,
        1001,
        "not-a-number",
    ],
)
def test_generic_query_rejects_invalid_page_size(
    page_size,
) -> None:
    with pytest.raises(
        ValueError,
        match="page_size",
    ):
        resolve_operation(
            "it_glue.entity.query",
            {
                "entity": "Organizations",
                "page_size": page_size,
            },
        )


@pytest.mark.parametrize(
    "page_number",
    [
        0,
        "not-a-number",
    ],
)
def test_generic_query_rejects_invalid_page_number(
    page_number,
) -> None:
    with pytest.raises(
        ValueError,
        match="page_number",
    ):
        resolve_operation(
            "it_glue.entity.query",
            {
                "entity": "Organizations",
                "page_number": page_number,
            },
        )


def test_document_null_folder_filter_reaches_http_request(monkeypatch):
    from urllib.parse import parse_qs, urlsplit
    from connectors.core import http_transport
    from connectors.core.http_transport import UrlLibJsonHttpTransport

    observed = []
    class Response:
        headers = {}
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def read(self):
            return b'{"data": []}'

    def send(request, timeout):
        observed.append(parse_qs(urlsplit(request.full_url).query))
        return Response()

    monkeypatch.setattr(http_transport, "urlopen", send)
    transport = UrlLibJsonHttpTransport()
    for filters in ({"document_folder_id": None}, {"document_folder_id": 0}, {}):
        method, path, params = resolve_operation(
            "it_glue.document.search", {"organization_id": 42, "filters": filters}
        )
        transport.request(method=method, url="https://example.invalid" + path,
                          headers={}, params=params)
    assert observed == [
        {"filter[document_folder_id]": ["null"]},
        {"filter[document_folder_id]": ["0"]},
        {},
    ]


def test_internal_it_glue_user_access_queries_are_read_only():
    assert resolve_operation("it_glue.user.search", {"email": "user@example.com"}) == (
        "GET", "/users", {"filter[email]": "user@example.com"}
    )
    assert resolve_operation("it_glue.user.document_authorization.get", {"user_id": 12}) == (
        "GET", "/users/12", {"check_authorization": "Document"}
    )
    with pytest.raises(ValueError):
        resolve_operation("it_glue.user.search", {})
    with pytest.raises(ValueError):
        resolve_operation("it_glue.user.document_authorization.get", {"user_id": "bad"})


@pytest.mark.parametrize("email", ["", "   ", None, "invalid"])
def test_internal_user_search_requires_email(email):
    with pytest.raises(ValueError):
        resolve_operation("it_glue.user.search", {"email": email})


@pytest.mark.parametrize("user_id", [0, -1, True, None])
def test_internal_user_authorization_requires_positive_id(user_id):
    with pytest.raises(ValueError):
        resolve_operation("it_glue.user.document_authorization.get", {"user_id": user_id})


def test_internal_it_glue_group_membership_read():
    assert resolve_operation("it_glue.group.membership.get", {"group_id": 8}) == (
        "GET", "/groups/8", {"include": "users,organizations,resource_type_restrictions"}
    )


@pytest.mark.parametrize("group_id", [0, -1, True, None, "invalid"])
def test_group_membership_requires_positive_group_id(group_id):
    with pytest.raises(ValueError):
        resolve_operation("it_glue.group.membership.get", {"group_id": group_id})
