"""HTTP boundary tests for Owner-only Grafana MSA mapping controls."""
import json
from http.server import ThreadingHTTPServer
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from kernel.client_boundaries.repositories import InMemoryClientBoundaryRepository
from jason_runtime.itglue_msa_control_http import make_handler
from jason_runtime.itglue_msa_mapping import GovernedMsaMapping

from test_itglue_msa_mapping import Audit, Approval, FakeCatalog, NOW, POLICY


TOKEN = "synthetic-jason-grafana-msa-mapping-token-123456789"


@pytest.fixture
def running_service():
    running = []

    def start(*, allow_write=False, approved=True):
        catalog, repository, approval, audit = (
            FakeCatalog(), InMemoryClientBoundaryRepository(), Approval(approved), Audit(),
        )
        control = GovernedMsaMapping(
            inventory=catalog, boundaries=repository,
            audit=audit, approval=approval, policy=POLICY, now=lambda: NOW,
        )
        handler = make_handler(
            control=control, service_token=TOKEN,
            allowed_owners=frozenset({"admin"}),
            candidate_ids=(101,), write_enabled=allow_write,
            organization_search=lambda name: (
                [{"org_id": "202", "name": "Example Managed Client"}]
                if "Example" in name else []
            ),
        )
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        running.append((server, thread))
        return server.server_address[1], repository, approval, audit

    yield start
    for server, thread in running:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def call(port, path, *, body=None, actor="admin", token=TOKEN):
    raw = json.dumps(body).encode() if body is not None else None
    headers = {"Accept": "application/json"}
    if actor is not None:
        headers["X-Grafana-User"] = actor
    if token is not None:
        headers["Authorization"] = "Bearer " + token
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = Request(
        f"http://127.0.0.1:{port}" + path,
        headers=headers, data=raw,
        method="POST" if body is not None else "GET",
    )
    try:
        with urlopen(req, timeout=5) as response:
            return response.status, json.load(response)
    except HTTPError as err:
        return err.code, json.loads(err.read())


def preview(port):
    return call(port, "/itglue-msa/preview", body={
        "company_id": 101, "itglue_org_id": 202,
    })


def test_only_authenticated_owner_can_list_customers(running_service):
    port, repo, approval, audit = running_service()
    for actor, token in [(None, TOKEN), ("non-owner", TOKEN), ("admin", "invalid"), ("admin", None)]:
        status, payload = call(port, "/itglue-msa/clients", actor=actor, token=token)
        assert status == 403
        assert payload["error"] == "access_denied"
    code, body = call(port, "/itglue-msa/clients")
    assert code == 200
    assert body["clients"][0]["company_id"] == 101
    assert body["clients"][0]["msa_contract_count"] == 1
    assert body["clients"][0]["status"] == "unmapped"
    assert body["write_enabled"] is False
    assert repo.find_active_for_client(client_id="101", provider="it_glue") is None


def test_search_organizations_and_exact_client(running_service):
    port, *_ = running_service()
    assert call(port, "/itglue-msa/organizations?name=Example")[1]["organizations"][0]["org_id"] == "202"
    assert call(port, "/itglue-msa/clients?company_id=101")[0] == 200
    assert call(port, "/itglue-msa/clients?company_id=")[0] == 200
    assert call(port, "/itglue-msa/clients?name=Example")[1]["clients"][0]["company_id"] == 101
    assert call(port, "/itglue-msa/clients?company_id=101&name=Example")[0] == 409
    assert call(port, "/itglue-msa/organizations?name=")[1]["organizations"] == []
    assert call(port, "/itglue-msa/clients?unknown=field")[0] == 409


def test_readonly_profile_cannot_confirm_even_with_approved_callback(running_service):
    port, repo, approval, audit = running_service(allow_write=False)
    code, review = preview(port)
    assert code == 200
    assert review["status"] == "review_required"
    code, result = call(port, "/itglue-msa/confirm", body={
        "review_token": review["review_token"],
        "scope_sha256": review["scope_sha256"],
        "confirmation": review["required_confirmation"],
        "approval_reference": "owner-action-20261203",
    })
    assert code == 403
    assert result["error"] == "mapping_activation_not_approved"
    assert not approval.calls
    assert repo.find_active_for_client(client_id="101", provider="it_glue") is None


def test_exact_approval_and_authenticated_owner_required_for_write(running_service):
    port, repo, approval, audit = running_service(allow_write=True, approved=True)
    code, review = preview(port)
    assert code == 200
    body = {
        "review_token": review["review_token"],
        "scope_sha256": review["scope_sha256"],
        "confirmation": review["required_confirmation"],
        "approval_reference": "owner-action-20261203",
    }
    assert call(port, "/itglue-msa/confirm", body=body, actor="other")[0] == 403
    code, result = call(port, "/itglue-msa/confirm", body=body)
    assert code == 200
    assert result["status"] == "verified"
    assert repo.find_active_for_client(client_id="101", provider="it_glue").external_tenant_id == "202"
    assert len(approval.calls) == 1
    assert len(audit.events) == 3
    assert [x[0] for x in audit.events] == [
        "client_boundary.mapping.preview_read",
        "client_boundary.mapping.requested",
        "client_boundary.mapping.verified",
    ]
    assert call(port, "/itglue-msa/confirm", body=body)[0] == 403


def test_missing_canonical_action_approval_blocks_mutation(running_service):
    port, repo, approval, audit = running_service(allow_write=True, approved=False)
    _, review = preview(port)
    code, _ = call(port, "/itglue-msa/confirm", body={
        "review_token": review["review_token"],
        "scope_sha256": review["scope_sha256"],
        "confirmation": review["required_confirmation"],
        "approval_reference": "owner-action-20261203",
    })
    assert code == 403
    assert [x[0] for x in audit.events] == ["client_boundary.mapping.preview_read"]
    assert repo.find_active_for_client(client_id="101", provider="it_glue") is None


def test_extra_fields_cannot_supply_impersonated_actor_or_org_scope(running_service):
    port, repo, approval, audit = running_service(allow_write=True)
    assert call(port, "/itglue-msa/preview", body={
        "company_id": 101, "itglue_org_id": 202, "actor": "admin",
    })[0] == 409
    assert repo.find_active_for_client(client_id="101", provider="it_glue") is None


def test_token_validation_requires_separate_service_credential():
    with pytest.raises(ValueError, match="SERVICE_TOKEN_REQUIRED"):
        make_handler(
            control=object(), service_token="short",
            allowed_owners=frozenset({"admin"}),
        )
