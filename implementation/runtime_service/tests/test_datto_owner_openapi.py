"""Offline source-only DRMM generic operation and approval-boundary tests."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from connectors.core.contracts import ConnectorContext, ConnectorRequest, ConnectorAuthorizationError
from connectors.core.openapi_operation import compile_openapi_operation
from jason_runtime.datto_owner_api import DattoRmmOwnerOpenAPIConnector

BASE = "https://vidal-api.centrastage.net/api"
SPEC = {
    "openapi": "3.1.0",
    "servers": [{"url": BASE}],
    "components": {"schemas": {
        "Site": {"type": "object", "required": ["name"], "properties": {
            "name": {"type": "string"}, "description": {"type": "string"},
        }, "additionalProperties": False},
    }},
    "paths": {
        "/v2/site": {
            "put": {"operationId": "create", "requestBody": {
                "required": True, "content": {"application/json": {
                    "schema": {"$ref": "#/components/schemas/Site"},
                }},
            }, "responses": {"200": {"description": "OK"}}},
        },
        "/v2/site/{siteUid}": {
            "get": {"operationId": "getSite", "parameters": [
                {"name": "siteUid", "in": "path", "required": True,
                 "schema": {"type": "string"}},
            ], "responses": {"200": {"content": {
                "application/json": {"schema": {"type": "object"}},
            }}}},
            "post": {"operationId": "update", "parameters": [
                {"name": "siteUid", "in": "path", "required": True,
                 "schema": {"type": "string"}},
            ], "requestBody": {"required": True, "content": {
                "application/json": {"schema": {"$ref": "#/components/schemas/Site"}},
            }}, "responses": {"200": {"description": "OK"}}},
        },
        "/v2/site/{siteUid}/variable/{variableId}": {
            "delete": {"operationId": "deleteSiteVariable", "parameters": [
                {"name": "siteUid", "in": "path", "required": True,
                 "schema": {"type": "string"}},
                {"name": "variableId", "in": "path", "required": True,
                 "schema": {"type": "integer", "minimum": 1}},
            ], "responses": {"200": {"description": "OK"}}},
        },
        "/v2/account/sites": {
            "get": {"operationId": "getSites", "parameters": [
                {"name": "page", "in": "query", "schema": {"type": "integer"}},
                {"name": "max", "in": "query", "schema": {"type": "integer"}},
            ], "responses": {"200": {"content": {
                "application/json": {"schema": {"type": "object"}},
            }}}},
        },
    },
}


class Secrets:
    def resolve(self, logical_name, context):
        assert logical_name == "datto_rmm.execution"
        return {
            "api_url": "https://vidal-api.centrastage.net",
            "api_key": "ephemeral-test",
            "api_secret": "ephemeral-test",
        }


class Audit:
    def __init__(self):
        self.events = []

    def record(self, event, context, details):
        self.events.append((event, details))


class Transport:
    def __init__(self):
        self.calls = []
        self.spec = deepcopy(SPEC)

    def request(self, **kwargs):
        self.calls.append(kwargs)
        if kwargs["url"].endswith("/api/v3/api-docs/Datto-RMM"):
            return deepcopy(self.spec)
        return {"providerResult": "accepted", "pageDetails": {"nextPageUrl": None}}


def request(operation_id, **args):
    return ConnectorRequest(
        context=ConnectorContext(
            correlation_id="offline-test", principal_id="signed-human-owner",
            organization_id="aot", client_id=None,
            capability="datto_rmm.owner.operation", mode="execute",
            requester_kind="human",
        ),
        arguments={"operation_id": operation_id, **args},
    )


class OwnerOpenAPITests(TestCase):
    def compile(self, operation_id, **args):
        return compile_openapi_operation(
            spec=SPEC, api_url=BASE,
            arguments={"operation_id": operation_id, **args},
            expected_host_suffix="-api.centrastage.net",
        )

    def test_read_and_pagination_preserved(self):
        op = self.compile("getSites", query_arguments={"page": 0, "max": 250})
        self.assertEqual((op.method, op.path), ("GET", "/v2/account/sites"))
        self.assertEqual(op.query_arguments, {"page": 0, "max": 250})
        self.assertFalse(op.action)

    def test_create_update_delete_from_same_schema_without_per_endpoint_code(self):
        create = self.compile("create", payload={"name": "synthetic"})
        update = self.compile("update", path_arguments={"siteUid": "abcd"},
                              payload={"name": "updated"})
        delete = self.compile("deleteSiteVariable",
                              path_arguments={"siteUid": "abcd", "variableId": 42})
        self.assertEqual(create.method, "PUT")
        self.assertEqual(create.path, "/v2/site")
        self.assertEqual(update.path, "/v2/site/abcd")
        self.assertEqual(delete.path, "/v2/site/abcd/variable/42")
        self.assertEqual(delete.method, "DELETE")

    def test_no_undeclared_or_unsafe_inputs(self):
        with self.assertRaises(ValueError):
            self.compile("getSite", path_arguments={"siteUid": "../other"})
        with self.assertRaises(ValueError):
            self.compile("getSite", path_arguments={"siteUid": "a%2fb"})
        with self.assertRaises(ValueError):
            self.compile("getSites", query_arguments={"url": "https://evil.invalid"})
        with self.assertRaises(ValueError):
            self.compile("create", payload={"name": "test", "notDeclared": "x"})
        with self.assertRaises(ValueError):
            self.compile("create", payload={"description": "missing required name"})
        with self.assertRaises(ValueError):
            self.compile("getSites", payload={"key": "anything"})

    def test_untrusted_zone_and_unknown_operation_fail_closed(self):
        bad = deepcopy(SPEC)
        bad["servers"] = [{"url": "https://attacker.invalid/api"}]
        with self.assertRaises(PermissionError):
            compile_openapi_operation(spec=bad, api_url=BASE,
                                      arguments={"operation_id": "getSites"},
                                      expected_host_suffix="-api.centrastage.net")
        with self.assertRaises(PermissionError):
            self.compile("inventedOperation")
        with self.assertRaises(PermissionError):
            compile_openapi_operation(spec=SPEC, api_url="http://vidal-api.centrastage.net/api",
                                      arguments={"operation_id": "getSites"},
                                      expected_host_suffix="-api.centrastage.net")

    def test_provider_plan_is_exactly_bound_and_direct_execute_denied(self):
        transport, audit = Transport(), Audit()
        connector = DattoRmmOwnerOpenAPIConnector(
            secrets=Secrets(), transport=transport, audit=audit,
            owner_authority=lambda ctx: ctx.principal_id == "signed-human-owner",
            operation_authority=lambda ctx, op: True,
        )
        with patch("jason_runtime.datto_owner_api.acquire_access_token",
                   return_value=SimpleNamespace(token_type="Bearer", access_token="test-only")):
            req = request("getSites", query_arguments={"page": 0})
            with self.assertRaises(ConnectorAuthorizationError):
                connector.execute(req)
            plan = connector.prepare_governed_execution(req)
            self.assertEqual(plan.action_method, "GET")
            self.assertEqual(plan.parameters["schema_digest"],
                             plan.opaque.operation.schema_digest)
            result = connector.execute_governed_execution(plan)
            self.assertTrue(result.data["jasonVerification"]["readbackVerified"])
            self.assertEqual(result.data["providerResponse"]["pageDetails"],
                             {"nextPageUrl": None})
            with self.assertRaises(PermissionError):
                connector.execute_governed_execution(
                    replace(plan, normalized_path="/api/v2/account/users"))
            transport.spec["info"] = {"version": "modified"}
            with self.assertRaises(PermissionError):
                connector.execute_governed_execution(plan)

    def test_write_does_not_claim_readback(self):
        connector = DattoRmmOwnerOpenAPIConnector(
            secrets=Secrets(), transport=Transport(), audit=Audit(),
            owner_authority=lambda ctx: ctx.principal_id == "signed-human-owner",
            operation_authority=lambda ctx, op: True,
        )
        with patch("jason_runtime.datto_owner_api.acquire_access_token",
                   return_value=SimpleNamespace(token_type="Bearer", access_token="test-only")):
            plan = connector.prepare_governed_execution(
                request("create", payload={"name": "synthetic"}))
            result = connector.execute_governed_execution(plan)
            self.assertTrue(result.data["jasonVerification"]["providerAccepted"])
            self.assertFalse(result.data["jasonVerification"]["readbackVerified"])
            self.assertIn("DATTO_OWNER_WRITE_REQUIRES_INDEPENDENT_READBACK", result.warnings)

    def test_missing_or_denied_operation_risk_policy_denies_write(self):
        req = request("create", payload={"name": "synthetic"})
        for guard in (None, lambda ctx, op: False):
            connector = DattoRmmOwnerOpenAPIConnector(
                secrets=Secrets(), transport=Transport(), audit=Audit(),
                owner_authority=lambda ctx: True,
                operation_authority=guard,
            )
            with patch("jason_runtime.datto_owner_api.acquire_access_token",
                       return_value=SimpleNamespace(token_type="Bearer", access_token="test-only")):
                with self.assertRaises(ConnectorAuthorizationError):
                    connector.prepare_governed_execution(req)

    def test_missing_independent_owner_authority_denied(self):
        connector = DattoRmmOwnerOpenAPIConnector(
            secrets=Secrets(), transport=Transport(), audit=Audit(),
        )
        with self.assertRaises(ConnectorAuthorizationError):
            connector.prepare_governed_execution(request("getSites"))

    def test_technician_and_client_scoped_requests_denied(self):
        connector = DattoRmmOwnerOpenAPIConnector(
            secrets=Secrets(), transport=Transport(), audit=Audit(),
            owner_authority=lambda ctx: ctx.principal_id == "signed-human-owner",
            operation_authority=lambda ctx, op: True,
        )
        source = request("getSites")
        for changed in (
            replace(source.context, requester_kind="service"),
            replace(source.context, client_id="client-other"),
            replace(source.context, organization_id="other"),
            replace(source.context, mode="observe"),
            replace(source.context, principal_id="other-technician"),
        ):
            with self.assertRaises(ConnectorAuthorizationError):
                connector.prepare_governed_execution(replace(source, context=changed))


if __name__ == "__main__":
    import unittest
    unittest.main()