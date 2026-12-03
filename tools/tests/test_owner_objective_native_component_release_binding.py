"""A signed coordinated release must match actual Runtime/MCP identities.

The Root source SHA and Runtime projection SHA may differ; their independent
cryptographic authorizations cannot be substituted for each other.
"""
from copy import deepcopy
import pytest

from tools.owner_objective_current_install import InitialAnchorHost

RUNTIME = "b131a507bd5d7fb7d606569b65b465ba78f2254d"
MCP = "76dd365b69e59737e76e51a2b59091fc69504ebb"
ORIGINAL_ROOT_SOURCE = "377c5d276f7df9aba8a1d31f97cce011136f2fcf"


def fixture():
    consumers = {
        "jason-runtime": {"source_sha": RUNTIME, "id": "a" * 64,
                          "image": "sha256:" + "1" * 64},
        "jason-mcp-pilot": {"source_sha": MCP, "id": "b" * 64,
                            "image": "sha256:" + "2" * 64},
    }
    receipt = dict(
        schema_version="3.0", status="verified_component_release",
        release_id="release-" + RUNTIME[:16],
        manifest_sha256="7"*64, scope_sha256="8"*64,
        release_policy_sha256="9"*64,
        components={
            "jason-runtime": dict(revision=RUNTIME, container_id="a" * 64,
                                  image_id="sha256:" + "1" * 64),
            "jason-mcp-pilot": dict(revision=MCP, container_id="b" * 64,
                                    image_id="sha256:" + "2" * 64),
            "jason-teams-gateway": dict(revision="c" * 40,
                                        container_id="d" * 64,
                                        image_id="sha256:" + "3" * 64),
        },
    )
    return receipt, consumers


def test_current_mcp_only_coordinated_release_is_valid_with_old_runtime():
    receipt, consumers = fixture()
    receipt["release_id"] = "release-" + MCP[:16]
    assert receipt["components"]["jason-runtime"]["revision"] != MCP
    assert InitialAnchorHost._verify_native_component_release(receipt, consumers) is None


def test_teams_only_lineage_without_live_consumer_binding_is_rejected():
    receipt, consumers = fixture()
    receipt["release_id"] = "release-" + "c" * 16
    with pytest.raises(PermissionError, match="INITIAL_COMPATIBILITY_RELEASE_REQUIRED"):
        InitialAnchorHost._verify_native_component_release(receipt, consumers)


def test_verified_component_release_uses_actual_signed_runtime_projection():
    receipt, consumers = fixture()
    # A distinct, independently reviewed Root source is intentionally valid.
    assert ORIGINAL_ROOT_SOURCE != RUNTIME != MCP
    assert InitialAnchorHost._verify_native_component_release(receipt, consumers) is None


@pytest.mark.parametrize("mutation", [
    ("release_id", "release-" + "a" * 16),
    ("schema_version", "2.0"),
    ("status", "eligible_not_approved"),
    ("scope_sha256", "not_a_digest"),
    ("manifest_sha256", "not_a_digest"),
    ("components", {}),
])
def test_foreign_release_cannot_satisfy_native_admission(mutation):
    receipt, consumers = fixture()
    receipt[mutation[0]] = mutation[1]
    with pytest.raises(PermissionError, match="NATIVE_OBJECTIVE_INSTALL_INITIAL_COMPATIBILITY"):
        InitialAnchorHost._verify_native_component_release(receipt, consumers)


@pytest.mark.parametrize("component,field,value", [
    ("jason-runtime", "revision", MCP),
    ("jason-mcp-pilot", "revision", RUNTIME),
    ("jason-runtime", "container_id", "f" * 64),
    ("jason-mcp-pilot", "image_id", "sha256:" + "0" * 64),
])
def test_component_mismatch_fails_closed(component,field,value):
    receipt, consumers = fixture()
    receipt["components"][component][field] = value
    with pytest.raises(PermissionError, match="EXACT_COMPONENT_BINDING"):
        InitialAnchorHost._verify_native_component_release(receipt, consumers)


def test_actual_container_source_mismatch_fails_closed():
    receipt, consumers = fixture()
    consumers["jason-mcp-pilot"]["source_sha"] = RUNTIME
    with pytest.raises(PermissionError, match="EXACT_COMPONENT_BINDING"):
        InitialAnchorHost._verify_native_component_release(receipt, consumers)


def test_missing_or_foreign_component_rejected():
    receipt, consumers = fixture()
    receipt["components"].pop("jason-teams-gateway")
    with pytest.raises(PermissionError, match="RELEASE_SCHEMA"):
        InitialAnchorHost._verify_native_component_release(receipt, consumers)
    receipt, consumers = fixture()
    consumers["owner-admin"] = consumers["jason-runtime"]
    with pytest.raises(PermissionError, match="RELEASE_SCHEMA"):
        InitialAnchorHost._verify_native_component_release(receipt, consumers)
