"""Offline source-only DRMM generic operation and approval-boundary tests."""
from __future__ import annotations

from copy import deepcopy
import json
from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from connectors.core.contracts import ConnectorContext, ConnectorRequest, ConnectorAuthorizationError, ConnectorTransportError
from connectors.core.openapi_operation import compile_openapi_operation
from jason_runtime.datto_owner_api import DattoRmmOwnerOpenAPIConnector, DattoOwnerUnverifiedMutation
from orchestrator.service import ProviderOutcomeIndeterminate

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

    def test_pre_main_discovered_account_variables_read_uses_generic_owner_path(self):
        # Account-level variables were not in Jason's named capability registry.
        # A vendor-declared operation must work without adding an endpoint handler.
        vendor = deepcopy(SPEC)
        vendor["paths"]["/v2/account/variables"] = {
            "get": {
                "operationId": "getAccountVariables",
                "parameters": [
                    {"name": name, "in": "query", "required": False,
                     "schema": {"type": "integer"}}
                    for name in ("page", "max")
                ],
                "responses": {"200": {"content": {
                    "application/json": {"schema": {"type": "object"}},
                }}},
            },
        }

        class AccountVariablesTransport(Transport):
            def __init__(self):
                super().__init__()
                self.spec = vendor

            def request(self, **kwargs):
                self.calls.append(kwargs)
                if kwargs["url"].endswith("/api/v3/api-docs/Datto-RMM"):
                    return deepcopy(self.spec)
                if (kwargs["method"] == "GET"
                    and kwargs["url"] == BASE + "/v2/account/variables"
                    and kwargs["params"] == {"page": 0, "max": 100}):
                    return {"variables": [
                        {"id": 11, "name": "AOT_TEST_PUBLIC", "value": "visible", "masked": False},
                        {"id": 12, "name": "AOT_TEST_PRIVATE", "value": "test-only-secret", "masked": True},
                    ], "pageDetails": {"count": 2, "totalCount": 2}}
                raise AssertionError("Unexpected simulated provider request")

        transport = AccountVariablesTransport()
        connector = DattoRmmOwnerOpenAPIConnector(
            secrets=Secrets(), transport=transport, audit=Audit(),
            owner_authority=lambda ctx: ctx.principal_id == "signed-human-owner",
            operation_authority=lambda ctx, op: True,
        )
        args = request("getAccountVariables", query_arguments={"page": 0, "max": 100})
        with patch("jason_runtime.datto_owner_api.acquire_access_token",
                   return_value=SimpleNamespace(token_type="Bearer", access_token="test-only")):
            result = connector.execute_governed_execution(
                connector.prepare_governed_execution(args))
            self.assertTrue(result.data["jasonVerification"]["readbackVerified"])
            rows = result.data["providerResponse"]["variables"]
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["name"], "AOT_TEST_PUBLIC")
            self.assertEqual(rows[0]["value"], "visible")
            self.assertEqual(rows[1]["name"], "AOT_TEST_PRIVATE")
            self.assertEqual(rows[1]["value"], "[REDACTED]")
            self.assertEqual(result.data["providerResponse"]["pageDetails"]["totalCount"], 2)
            self.assertEqual([c["method"] for c in transport.calls], ["GET", "GET", "GET"])
            self.assertEqual(sum(c["url"].endswith("/v2/account/variables")
                                 for c in transport.calls), 1)
            for invalid in (
                replace(args.context, principal_id="unverified-technician"),
                replace(args.context, organization_id="different-tenant"),
                replace(args.context, client_id="customer"),
            ):
                with self.assertRaises(ConnectorAuthorizationError):
                    connector.prepare_governed_execution(replace(args, context=invalid))
            self.assertEqual(len(transport.calls), 3)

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

    def test_plan_payload_is_digest_bound_without_secret_plaintext(self):
        connector = DattoRmmOwnerOpenAPIConnector(
            secrets=Secrets(), transport=Transport(), audit=Audit(),
            owner_authority=lambda ctx: True,
            operation_authority=lambda ctx, op: True,
        )
        secret_value = "DONOTLOG_SECRET_20261211"
        with patch("jason_runtime.datto_owner_api.acquire_access_token",
                   return_value=SimpleNamespace(token_type="Bearer", access_token="test-only")):
            prepared = connector.prepare_governed_execution(request(
                "create", payload={"name": "test", "description": secret_value},
            ))
            serializable = json.dumps({
                "payload": prepared.payload, "parameters": prepared.parameters,
                "path": prepared.normalized_path,
            })
            self.assertNotIn(secret_value, serializable)
            self.assertIn("payload_sha256", prepared.payload)
            with self.assertRaises(DattoOwnerUnverifiedMutation):
                connector.execute_governed_execution(prepared)
            with self.assertRaises(PermissionError):
                connector.execute_governed_execution(replace(
                    prepared, payload={"payload_sha256": "0" * 64,
                                       "payload_fields": ["name", "description"]},
                ))

    def test_write_without_readback_is_indeterminate_not_success(self):
        audit = Audit()
        connector = DattoRmmOwnerOpenAPIConnector(
            secrets=Secrets(), transport=Transport(), audit=audit,
            owner_authority=lambda ctx: ctx.principal_id == "signed-human-owner",
            operation_authority=lambda ctx, op: True,
        )
        with patch("jason_runtime.datto_owner_api.acquire_access_token",
                   return_value=SimpleNamespace(token_type="Bearer", access_token="test-only")):
            plan = connector.prepare_governed_execution(
                request("create", payload={"name": "synthetic"}))
            with self.assertRaises(DattoOwnerUnverifiedMutation):
                connector.execute_governed_execution(plan)
        self.assertEqual(
            [event for event, details in audit.events
             if event == "connector.indeterminate"],
            ["connector.indeterminate"],
        )
        self.assertEqual(
            next(details for event, details in audit.events
                 if event == "connector.indeterminate")["automatic_retry"],
            False,
        )

    def test_sensitive_datto_provider_fields_are_sanitized_before_result(self):
        class SecretBearingTransport(Transport):
            def request(self, **kwargs):
                self.calls.append(kwargs)
                if kwargs["url"].endswith("/api/v3/api-docs/Datto-RMM"):
                    return deepcopy(self.spec)
                if kwargs["method"] == "GET":
                    return {
                        "sites": [{
                            "uid": "example",
                            "proxySettings": {"password": "TEST_PASSWORD_NOT_FOR_OUTPUT"},
                            "apiSecretKey": "TEST_API_SECRET_NOT_FOR_OUTPUT",
                        }],
                        "pageDetails": {"count": 1, "totalCount": 1},
                    }
                raise AssertionError(kwargs)
        connector = DattoRmmOwnerOpenAPIConnector(
            secrets=Secrets(), transport=SecretBearingTransport(), audit=Audit(),
            owner_authority=lambda context: True,
            operation_authority=lambda context, operation: True,
        )
        with patch("jason_runtime.datto_owner_api.acquire_access_token",
                   return_value=SimpleNamespace(token_type="Bearer", access_token="test-only")):
            plan = connector.prepare_governed_execution(request("getSites"))
            result = connector.execute_governed_execution(plan)
        body = result.data["providerResponse"]["sites"][0]
        self.assertEqual(body["proxySettings"]["password"], "[REDACTED]")
        self.assertEqual(body["apiSecretKey"], "[REDACTED]")
        self.assertEqual(body["uid"], "example")
        self.assertTrue(result.data["jasonVerification"]["providerResponseProtected"])
        self.assertNotIn("TEST_PASSWORD_NOT_FOR_OUTPUT", str(result.data))
        self.assertNotIn("TEST_API_SECRET_NOT_FOR_OUTPUT", str(result.data))

    def test_datto_401_403_reject_write_but_not_supported_update_or_delete_route(self):
        class RestrictedDattoTransport(Transport):
            status_code = 403

            def request(self, **kwargs):
                self.calls.append(kwargs)
                if kwargs["url"].endswith("/api/v3/api-docs/Datto-RMM"):
                    return deepcopy(self.spec)
                if kwargs["method"] in ("POST", "DELETE"):
                    raise ConnectorTransportError(
                        "Datto rejected operation", status_code=self.status_code
                    )
                raise AssertionError(kwargs)

        # These are distinct layers. Jason compiles and approves an operation
        # independent of Datto account permissions; the provider may reject
        # either UPDATE or DELETE and must be reported as the actual source.
        cases = (
            ("update", {"path_arguments": {"siteUid": "site-demo"},
                        "payload": {"name": "nonproduction-test"}}, "POST"),
            ("deleteSiteVariable", {"path_arguments": {
                "siteUid": "site-demo", "variableId": 42,
            }}, "DELETE"),
        )
        for code in (401, 403):
            for operation_id, arguments, method in cases:
                with self.subTest(status=code, operation_id=operation_id):
                    transport, audit = RestrictedDattoTransport(), Audit()
                    transport.status_code = code
                    connector = DattoRmmOwnerOpenAPIConnector(
                        secrets=Secrets(), transport=transport, audit=audit,
                        owner_authority=lambda context: True,
                        operation_authority=lambda context, operation: True,
                    )
                    with patch("jason_runtime.datto_owner_api.acquire_access_token",
                               return_value=SimpleNamespace(
                                   token_type="Bearer", access_token="test-only",
                               )):
                        prepared = connector.prepare_governed_execution(
                            request(operation_id, **arguments)
                        )
                        self.assertEqual(prepared.action_method, method)
                        with self.assertRaisesRegex(
                            ConnectorAuthorizationError, f"DATTO_PROVIDER_HTTP_{code}",
                        ):
                            connector.execute_governed_execution(prepared)
                    self.assertEqual(sum(
                        entry["method"] == method for entry in transport.calls
                    ), 1)
                    self.assertEqual(
                        [event for event, _ in audit.events
                         if event == "connector.provider_denied"],
                        ["connector.provider_denied"],
                    )
                    self.assertNotIn(
                        "connector.completed",
                        [event for event, _ in audit.events],
                    )

    def test_uncertain_transport_write_is_central_indeterminate_and_single_attempt(self):
        self.assertTrue(issubclass(DattoOwnerUnverifiedMutation, ProviderOutcomeIndeterminate))
        class WriteTransport(Transport):
            def request(self, **kwargs):
                self.calls.append(kwargs)
                if kwargs["url"].endswith("/api/v3/api-docs/Datto-RMM"):
                    return deepcopy(self.spec)
                if kwargs["method"] == "PUT":
                    raise ConnectorTransportError("Datto HTTP 503", status_code=503)
                raise AssertionError(kwargs)
        transport, audit = WriteTransport(), Audit()
        connector = DattoRmmOwnerOpenAPIConnector(
            secrets=Secrets(), transport=transport, audit=audit,
            owner_authority=lambda ctx: True,
            operation_authority=lambda ctx, op: True,
        )
        with patch("jason_runtime.datto_owner_api.acquire_access_token",
                   return_value=SimpleNamespace(token_type="Bearer", access_token="test-only")):
            plan = connector.prepare_governed_execution(request(
                "create", payload={"name": "synthetic"},
            ))
            with self.assertRaises(ProviderOutcomeIndeterminate):
                connector.execute_governed_execution(plan)
        self.assertEqual(sum(x["method"] == "PUT" for x in transport.calls), 1)
        self.assertEqual(
            [event for event, data in audit.events if event == "connector.indeterminate"],
            ["connector.indeterminate"],
        )
        self.assertNotIn("connector.completed", [event for event, data in audit.events])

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

    def test_synthetic_provider_state_create_update_delete_exact_readback(self):
        state = {"site_exists": True, "name": "Original"}
        class StatefulTransport(Transport):
            def request(self, **kwargs):
                self.calls.append(kwargs)
                if kwargs["url"].endswith("/api/v3/api-docs/Datto-RMM"):
                    return deepcopy(self.spec)
                path = kwargs["url"].removeprefix("https://vidal-api.centrastage.net/api")
                if kwargs["method"] == "PUT" and path == "/v2/site":
                    state.update(site_exists=True, name=kwargs["json"]["name"])
                    return {"uid": "site-demo"}
                if kwargs["method"] == "POST" and path == "/v2/site/site-demo":
                    state["name"] = kwargs["json"]["name"]
                    return {"updated": True}
                if kwargs["method"] == "DELETE" and path == "/v2/site/site-demo":
                    state["site_exists"] = False
                    return {}
                if kwargs["method"] == "GET" and path == "/v2/site/site-demo":
                    if not state["site_exists"]:
                        raise ConnectorTransportError("Not found", status_code=404)
                    return {"uid": "site-demo", "name": state["name"]}
                raise AssertionError(kwargs)
        t = StatefulTransport()
        t.spec["paths"]["/v2/site/{siteUid}"]["delete"] = {
            "operationId": "deleteSite", "parameters": [
                {"name": "siteUid", "in": "path", "required": True,
                 "schema": {"type": "string"}},
            ], "responses": {"204": {"description": "Deleted"}},
        }
        connector = DattoRmmOwnerOpenAPIConnector(
            secrets=Secrets(), transport=t, audit=Audit(),
            owner_authority=lambda context: True,
            operation_authority=lambda context, operation: True,
        )
        with patch("jason_runtime.datto_owner_api.acquire_access_token",
                   return_value=SimpleNamespace(token_type="Bearer", access_token="test-only")):
            create_plan = connector.prepare_governed_execution(
                request("create", payload={"name": "Created"}))
            created = connector.execute_governed_execution(create_plan)
            self.assertTrue(created.data["jasonVerification"]["readbackVerified"])
            self.assertEqual(created.data["jasonVerification"]["reason"], "provider_fields_confirmed")

            update_plan = connector.prepare_governed_execution(request(
                "update", path_arguments={"siteUid": "site-demo"},
                payload={"name": "Updated"},
            ))
            updated = connector.execute_governed_execution(update_plan)
            self.assertTrue(updated.data["jasonVerification"]["readbackVerified"])

            delete_plan = connector.prepare_governed_execution(request(
                "deleteSite", path_arguments={"siteUid": "site-demo"},
            ))
            deleted = connector.execute_governed_execution(delete_plan)
            self.assertTrue(deleted.data["jasonVerification"]["readbackVerified"])
            self.assertEqual(deleted.data["jasonVerification"]["reason"], "exact_provider_item_absent")
        self.assertEqual(len([v for v in t.calls if v["method"] in ("PUT", "POST", "DELETE")]), 3)

    def test_provider_readback_never_claims_success_for_mismatched_record(self):
        class WrongTargetTransport(Transport):
            def request(self, **kwargs):
                if kwargs["url"].endswith("/api/v3/api-docs/Datto-RMM"):
                    return deepcopy(self.spec)
                if kwargs["method"] == "POST":
                    return {"updated": True}
                return {"uid": "wrong-site", "name": "Updated"}
        connector = DattoRmmOwnerOpenAPIConnector(
            secrets=Secrets(), transport=WrongTargetTransport(), audit=Audit(),
            owner_authority=lambda context: True,
            operation_authority=lambda context, operation: True,
        )
        with patch("jason_runtime.datto_owner_api.acquire_access_token",
                   return_value=SimpleNamespace(token_type="Bearer", access_token="test-only")):
            plan = connector.prepare_governed_execution(request(
                "update", path_arguments={"siteUid": "site-demo"},
                payload={"name": "Updated"},
            ))
            with self.assertRaises(DattoOwnerUnverifiedMutation):
                connector.execute_governed_execution(plan)

    def test_vendor_variable_routes_verify_empty_create_update_delete_results(self):
        vendor = deepcopy(SPEC)
        parameter = [
            {"name": "siteUid", "in": "path", "required": True,
             "schema": {"type": "string"}},
        ]
        body = {"content": {"application/json": {
            "schema": {"type": "object", "properties": {
                "name": {"type": "string"}, "value": {"type": "string"},
                "masked": {"type": "boolean"},
            }},
        }}, "required": True}
        vendor["paths"]["/v2/site/{siteUid}/variable"] = {
            "put": {"operationId": "createSiteVariable", "parameters": parameter,
                    "requestBody": body, "responses": {"200": {}}},
        }
        vendor["paths"]["/v2/site/{siteUid}/variable/{variableId}"].update({
            "post": {"operationId": "updateSiteVariable",
                     "parameters": parameter + [
                         {"name": "variableId", "in": "path", "required": True,
                          "schema": {"type": "integer"}},
                     ], "requestBody": body, "responses": {"200": {}}},
        })
        vendor["paths"]["/v2/site/{siteUid}/variables"] = {
            "get": {"operationId": "getSiteVariables", "parameters": parameter + [
                {"name": "page", "in": "query", "schema": {"type": "integer"}},
                {"name": "max", "in": "query", "schema": {"type": "integer"}},
            ], "responses": {"200": {"content": {"application/json": {
                "schema": {"type": "object", "properties": {
                    "variables": {"type": "array", "items": {"type": "object"}},
                    "pageDetails": {"type": "object"},
                }},
            }}}}},
        }

        class VariableTransport(Transport):
            def __init__(self):
                super().__init__()
                self.spec = vendor
                self.rows = [{"id": 7, "name": "unrelated", "value": "fixed", "masked": False}]
                self.hold_second_page = False
                self.mask_value = False

            def request(self, **kwargs):
                self.calls.append(kwargs)
                if kwargs["url"].endswith("/api/v3/api-docs/Datto-RMM"):
                    return deepcopy(self.spec)
                path = kwargs["url"].removeprefix(BASE)
                if kwargs["method"] == "PUT" and path.endswith("/variable"):
                    self.rows.append({"id": 42, **kwargs["json"]})
                    return {}   # Actual Datto success is documented without body
                if kwargs["method"] == "POST" and path.endswith("/variable/42"):
                    self.rows[-1].update(kwargs["json"])
                    return {}
                if kwargs["method"] == "DELETE" and path.endswith("/variable/42"):
                    self.rows = [item for item in self.rows if item["id"] != 42]
                    return {}
                if kwargs["method"] == "GET" and path.endswith("/variables"):
                    page = kwargs["params"]["page"]
                    if self.hold_second_page:
                        data = [dict(self.rows[0])] if page == 0 else []
                    else:
                        data = [dict(row) for row in self.rows[page:page+1]]
                    if self.mask_value:
                        for item in data:
                            if item.get("id") == 42:
                                item["value"] = "***"
                    return {
                        "pageDetails": {"count": len(data), "totalCount": len(self.rows)},
                        "variables": data,
                    }
                raise AssertionError(kwargs)

        transport = VariableTransport()
        connector = DattoRmmOwnerOpenAPIConnector(
            secrets=Secrets(), transport=transport, audit=Audit(),
            owner_authority=lambda context: True,
            operation_authority=lambda context, operation: True,
        )
        def run(op, **arguments):
            plan = connector.prepare_governed_execution(request(
                op, path_arguments={"siteUid": "site-demo", **arguments.pop("path_arguments", {})},
                **arguments,
            ))
            return connector.execute_governed_execution(plan).data["jasonVerification"]
        with patch("jason_runtime.datto_owner_api.acquire_access_token",
                   return_value=SimpleNamespace(token_type="Bearer",
                                                access_token="test-only")):
            created = run("createSiteVariable",
                          payload={"name": "JASON_API_CANARY", "value": "created", "masked": False})
            self.assertTrue(created["readbackVerified"], created)
            updated = run("updateSiteVariable", path_arguments={"variableId": 42},
                          payload={"name": "JASON_API_CANARY", "value": "updated"})
            self.assertTrue(updated["readbackVerified"], updated)
            transport.mask_value = True
            with self.assertRaises(DattoOwnerUnverifiedMutation):
                run("updateSiteVariable", path_arguments={"variableId": 42},
                    payload={"name": "JASON_API_CANARY", "value": "updated"})
            transport.mask_value = False
            transport.hold_second_page = True
            with self.assertRaises(DattoOwnerUnverifiedMutation):
                run("updateSiteVariable", path_arguments={"variableId": 42},
                    payload={"name": "JASON_API_CANARY", "value": "updated"})
            transport.hold_second_page = False
            deleted = run("deleteSiteVariable", path_arguments={"variableId": 42})
            self.assertTrue(deleted["readbackVerified"], deleted)
            self.assertEqual(deleted["reason"], "collection_exact_item_absent")
        self.assertEqual(len([v for v in transport.calls if v["method"] == "DELETE"]), 1)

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