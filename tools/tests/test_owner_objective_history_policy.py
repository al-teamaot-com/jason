"""Historical Teams evidence and current policy have separate trust inputs."""
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from tools import owner_objective_current_install as install


class HistoryPolicyTests(TestCase):
    def setUp(self):
        self.p = SimpleNamespace(
            APPROVAL_POLICY=Path("/test/policy"),
            hash_bytes=lambda raw: sha256(raw).hexdigest(),
            registration_for=lambda c: {"contracts": c["contracts"]})
        old = self.p.hash_bytes(b"old")
        new = self.p.hash_bytes(b"current")
        self.before = dict(policy_digest=old, policy_path="/test/policy",
                           gateway_keys=["gateway"], tenant_id="tenant", owner_oid="oid",
                           owner_identity_id="owner", requester_identity_id="service",
                           authority_db="authority", bindings_db="bindings",
                           activation_path="registration", operations=["maintenance"],
                           contracts=["v1"])
        self.current = dict(self.before, policy_digest=new)
        self.ports = dict(policy_digest=new)
        self.evidence = dict(policy_digest=old, unchanged_files={"/test/policy": old})

    def verify(self, raw=b"current"):
        with patch.object(install, "read", return_value=raw) as reader:
            install.RefreshHost._verify_history_policy(
                self.p, self.before, self.current, self.ports, self.evidence,
                signed_scope={"native_contracts_before": ["v1"], "native_contracts_after": ["v1"]})
            reader.assert_called_once_with(self.p.APPROVAL_POLICY, 1000, 0o600)

    def test_separately_pinned_policy_change(self):
        self.verify()
        self.assertNotEqual(self.before["policy_digest"], self.current["policy_digest"])

    def test_same_policy(self):
        self.current["policy_digest"] = self.ports["policy_digest"] = self.before["policy_digest"]
        self.verify(b"old")

    def test_historical_config_substitution(self):
        self.before["policy_digest"] = self.current["policy_digest"]
        with self.assertRaisesRegex(PermissionError, "HISTORY_POLICY_PIN"):
            self.verify()

    def test_historical_file_substitution(self):
        self.evidence["unchanged_files"]["/test/policy"] = self.current["policy_digest"]
        with self.assertRaisesRegex(PermissionError, "HISTORY_POLICY_PIN"):
            self.verify()

    def test_unregistered_policy_change(self):
        with self.assertRaisesRegex(PermissionError, "CURRENT_POLICY_PIN"):
            self.verify(b"unregistered")

    def test_stale_installed_context(self):
        self.ports["policy_digest"] = self.before["policy_digest"]
        with self.assertRaisesRegex(PermissionError, "CURRENT_POLICY_PIN"):
            self.verify()

    def test_identity_gateway_contract_or_path_change(self):
        for field in self.before.keys() - {"policy_digest"}:
            with self.subTest(field=field), patch.dict(self.before, {field: "changed"}):
                with self.assertRaisesRegex(PermissionError, "HISTORY_TRUST_CHANGED"):
                    self.verify()
