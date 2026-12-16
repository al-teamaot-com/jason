"""Owners API V2: source-only, passive discovery reuses the Autotask resolver."""
from copy import deepcopy

import pytest

from connectors.autotask.swagger_discovery import discover_swagger_operations
from connectors.autotask.swagger_operation import resolve_swagger_operation

API_ROOT = "https://example.invalid/atservicesrest/"
SCHEMA = {
    "swagger": "2.0",
    "host": "example.invalid",
    "basePath": "/atservicesrest",
    "definitions": {},
    "paths": {
        "/V1.0/Companies/{id}": {
            "get": {
                "operationId": "Company_Read",
                "tags": ["Companies"],
                "summary": "Read one company",
                "parameters": [
                    {"in": "path", "name": "id", "type": "integer", "required": True},
                ],
            },
            "delete": {
                "operationId": "Company_Delete",
                "tags": ["Companies"],
                "parameters": [
                    {"in": "path", "name": "id", "type": "integer", "required": True},
                ],
            },
        },
    },
}


def test_v2_discovery_reuses_vendor_operations_without_named_jason_capabilities():
    operations = discover_swagger_operations(spec=SCHEMA, api_url=API_ROOT)
    assert [o.operation_id for o in operations] == ["Company_Delete", "Company_Read"]
    assert operations[0].method == "DELETE"
    assert operations[1].parameters[0]["name"] == "id"
    assert operations[1].summary == "Read one company"
    selected = resolve_swagger_operation(
        spec=SCHEMA, api_url=API_ROOT,
        arguments={"operation_id": operations[1].operation_id,
                   "path_arguments": {"id": 45}},
    )
    assert selected.method == "GET"
    assert selected.path == "/V1.0/Companies/45"


def test_vendor_added_operation_is_available_without_a_new_code_capability():
    changed = deepcopy(SCHEMA)
    changed["paths"]["/V2.0/Services/query"] = {
        "post": {
            "operationId": "Services_Query",
            "tags": ["Services"],
            "parameters": [
                {"in": "body", "name": "model", "required": True,
                 "schema": {"type": "object", "properties": {
                     "limit": {"type": "integer"},
                 }}},
            ],
        },
    }
    seen = {o.operation_id: o for o in discover_swagger_operations(
        spec=changed, api_url=API_ROOT,
    )}
    assert len(seen) == 3
    assert seen["Services_Query"].method == "POST"
    selected = resolve_swagger_operation(
        spec=changed, api_url=API_ROOT,
        arguments={"operation_id": "Services_Query", "payload": {"limit": 5}},
    )
    assert selected.path == "/V2.0/Services/query"
    assert selected.body == {"limit": 5}


def test_v2_discovery_denies_mismatched_provider_zone():
    with pytest.raises(PermissionError, match="ZONE_MISMATCH"):
        discover_swagger_operations(
            spec=SCHEMA, api_url="https://outside.invalid/atservicesrest/",
        )


def test_v2_discovery_denies_ambiguous_vendor_operation_identity():
    changed = deepcopy(SCHEMA)
    changed["paths"]["/V1.0/Tickets/{id}"] = {
        "get": {
            "operationId": "Company_Read",
            "parameters": [
                {"in": "path", "name": "id", "type": "integer", "required": True},
            ],
        },
    }
    with pytest.raises(PermissionError, match="OPERATION_AMBIGUOUS"):
        discover_swagger_operations(spec=changed, api_url=API_ROOT)


def test_v2_discovery_never_silently_drops_unsupported_methods():
    changed = deepcopy(SCHEMA)
    changed["paths"]["/V1.0/Companies/{id}"]["head"] = {
        "operationId": "Company_Head",
    }
    with pytest.raises(PermissionError, match="METHOD_UNSUPPORTED"):
        discover_swagger_operations(spec=changed, api_url=API_ROOT)
