"""Provider evidence and policy verification; no external systems or credentials."""
from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import datetime, timezone
from types import SimpleNamespace
from copy import deepcopy
import unittest

from kernel.client_boundaries import BoundaryStatus
from jason_runtime.client_boundary_enrollment_policy import (
    DattoEdrMappingVerifier, validate_policy,
)


def fixture():
    return {"schema_version": "1.0", "policy_version": "fixture-v1", "enabled": True,
        "mapping": {"client_id": "client-fixture", "provider": "datto_edr", "external_tenant_id": "edr-org",
            "primary_domain": "example.test", "profile": "existing-profile", "application_id": "existing-app"},
        "proof": {"canonical_tenant_id": "graph-org", "company_id": 0, "company_name": "Fixture Company",
            "site_id": "rmm-site", "site_name": "Fixture Site", "resource_id": "dev-1", "agent_id": "agent-1",
            "hostname": "PC-1", "edr_org_name": "Fixture EDR Org"}}


class ProofTests(unittest.TestCase):
    def setUp(self):
        self.policy = validate_policy(fixture())
        self.mapping = self.policy.mapping
        self.canonical = SimpleNamespace(status=BoundaryStatus.VALIDATED,
            validated_at=datetime.now(timezone.utc), offboarded_at=None, external_scope_ids=(),
            primary_domain=self.mapping.primary_domain, external_tenant_id="graph-org")
        self.reverse = self.canonical
        self.calls = []
        self.responses = {
            "service.company.search": self.result("service.company.search", "autotask", "autotask.company.search",
                {"data": {"items": [{"id": 0, "companyName": "Fixture Company", "isActive": True}]}}),
            "endpoint.device.read": self.result("endpoint.device.read", "datto_rmm", "datto_rmm.device.get",
                {"record": {"resource_id": "dev-1", "hostname": "PC-1", "site_id": "rmm-site", "site": "Fixture Site"}}),
            "endpoint.security.status.read": self.result("endpoint.security.status.read", "datto_edr", "datto_edr.endpoint.status.read",
                {"data": {"match_count": 1, "resolved": True, "resource_matches": [
                    {"resource_id": "dev-1", "agent_id": "agent-1", "hostname": "PC-1", "organization_id": "edr-org",
                     "organization_name": "Fixture EDR Org", "active": True, "authorized": True}]}}),
        }

    @staticmethod
    def result(cap, provider, provider_cap, payload):
        return {"status": "succeeded", "stage": "completed", "capability": cap, "provider": provider,
            "correlation_id": "fresh-fixture", "evidence": {"provider": provider, "provider_capability": provider_cap, **payload}}

    def verifier(self):
        @contextmanager
        def reader():
            yield SimpleNamespace(find_active_for_client=lambda **kw: self.canonical,
                find_active_for_external_tenant=lambda **kw: self.reverse), None
        def execute(cap, args):
            self.calls.append((cap, args))
            return self.responses[cap]
        return DattoEdrMappingVerifier(current_policy=lambda: self.policy,
            reads=SimpleNamespace(execute=execute), open_reader=reader)

    def test_exact_fresh_governed_proof(self):
        self.assertEqual(self.verifier()(self.mapping), self.mapping)
        self.assertEqual(self.calls, [
            ("service.company.search", {"name": "Fixture Company", "page_size": 2}),
            ("endpoint.device.read", {"resource_id": "dev-1"}),
            ("endpoint.security.status.read", {"resource_id": "dev-1"})])

    def test_canonical_reverse_conflict_rejected_before_provider_reads(self):
        self.reverse = None
        with self.assertRaises(PermissionError): self.verifier()(self.mapping)
        self.assertEqual(self.calls, [])

    def test_unverified_company_or_duplicate_search_rejected(self):
        rows = self.responses["service.company.search"]["evidence"]["data"]["items"]
        rows.append(deepcopy(rows[0]))
        with self.assertRaises(PermissionError): self.verifier()(self.mapping)
        self.assertEqual(len(self.calls), 1)

    def test_company_scope_requires_current_enabled_client(self):
        from unittest.mock import patch
        from jason_runtime.client_boundary_enrollment_policy import enrollment_company_scope
        with patch("jason_runtime.client_boundary_enrollment_policy.load_installed_policy") as read:
            read.return_value = self.policy
            self.assertEqual(enrollment_company_scope("client-fixture"), (0, "Fixture Company"))
            self.assertIsNone(enrollment_company_scope("foreign"))
            for policy in (None, replace(self.policy, enabled=False)):
                read.return_value = policy
                self.assertIsNone(enrollment_company_scope("client-fixture"))

    def test_rmm_site_conflict_rejected(self):
        self.responses["endpoint.device.read"]["evidence"]["record"]["siteUid"] = "other"
        with self.assertRaises(PermissionError): self.verifier()(self.mapping)
        self.assertEqual(len(self.calls), 2)

    def test_edr_cross_org_and_agent_rejected(self):
        row = self.responses["endpoint.security.status.read"]["evidence"]["data"]["resource_matches"][0]
        for field, value in (("organization_id", "foreign"), ("agent_id", "foreign"), ("authorized", False)):
            before = row[field]
            row[field] = value
            with self.assertRaises(PermissionError): self.verifier()(self.mapping)
            row[field] = before

    def test_rmm_connector_operation_must_match_device_get(self):
        result = self.responses["endpoint.device.read"]
        for operation in ("datto_rmm.device.read", None):
            result["evidence"]["provider_capability"] = operation
            with self.assertRaises(PermissionError):
                self.verifier()(self.mapping)

    def test_untrusted_provider_result_rejected(self):
        self.responses["endpoint.device.read"]["provider"] = "foreign-provider"
        with self.assertRaises(PermissionError): self.verifier()(self.mapping)

    def test_proof_scope_digest_changes_with_exact_selectors(self):
        policy = replace(self.policy, proof=replace(self.policy.proof, agent_id="other"))
        self.assertNotEqual(policy.digest, self.policy.digest)
        self.assertNotEqual(policy.digest, replace(policy, enabled=False).digest)

    def test_no_wildcards_unknown_providers_or_bool_company(self):
        for key, value in (("agent_id", "*"), ("company_id", False), ("site_id", "")):
            d = fixture(); d["proof"][key] = value
            with self.assertRaises(PermissionError): validate_policy(d)
        d = fixture(); d["mapping"]["provider"] = "unknown"
        with self.assertRaises(PermissionError): validate_policy(d)


if __name__ == "__main__":
    unittest.main()
