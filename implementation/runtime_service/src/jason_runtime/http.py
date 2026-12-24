from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Mapping, Protocol


class TeamsConversationIngress(Protocol):
    def handle(self, envelope: Mapping[str, Any]) -> Mapping[str, Any]: ...


@dataclass(frozen=True, slots=True)
class HttpResponse:
    status_code: int
    body: Mapping[str, Any]

    def encoded(self) -> bytes:
        return json.dumps(
            dict(self.body),
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")


@dataclass(frozen=True, slots=True)
class RuntimeHttpApplication:
    """Small internal HTTP boundary around Jason's governed conversation ingress.

    This layer performs transport framing only. It does not bind human identity,
    select capabilities/providers, grant authority, resolve secrets, or execute
    connectors. Those decisions remain inside the governed Jason ingress/flow.
    """

    ingress: TeamsConversationIngress
    # Internal composition dependency only. This is never exposed through the HTTP
    # contract. Conversation Experience may reuse the same already-governed structured
    # reasoning runtime instead of recomposing a provider or resolving secrets again.
    conversation_reasoning_client: Any | None = None

    # Internal composition references for alternate governed ingress adapters.
    # These are never exposed through the Teams HTTP contract.
    governed_orchestrator: Any | None = None
    # Trusted in-process pilot issuance only; never exposed through HTTP.
    universal_approval_handler: Any | None = None
    native_approval_readback: Any | None = None
    # A source-only, trusted in-process preview/approval/readback service.
    # Not exposed as an unauthenticated HTTP route; inactive by default.
    authority_grant_workflow: Any | None = None
    authority_grant_enrollment_readback: Any | None = None
    client_boundary_enrollment_workflow: Any | None = None
    client_boundary_enrollment_readback: Any | None = None
    json_playbook_admin_workflow: Any | None = None
    json_playbook_admin_enrollment_readback: Any | None = None
    constant_contact_import_workflow: Any | None = None
    # Separate bounded GET-only reconciler. Never invoked by HTTP or the
    # production ticket worker; a governed standalone supervisor owns cadence.
    constant_contact_reconciliation_worker: Any | None = None
    identity_authority: Any | None = None
    capabilities: Any | None = None
    microsoft_identity_bindings: Any | None = None
    microsoft_user_directory: Any | None = None
    microsoft_owner_group_reader: Any | None = None
    # Same-thread bounded maintenance hook. The HTTP layer never invokes it from
    # request dispatch; JasonRuntimeHttpServer.service_actions() owns maintenance.
    maintenance: Any | None = None
    health_probe: Any | None = None
    document_validation_checker: Any | None = None

    max_body_bytes: int = 64 * 1024
    conversation_path: str = "/v1/openclaw/teams/conversation"

    def dispatch(
        self,
        *,
        method: str,
        path: str,
        headers: Mapping[str, str],
        body: bytes,
    ) -> HttpResponse:
        verb = method.upper().strip()
        request_path = path.split("?", 1)[0]

        if verb == "GET" and request_path == "/healthz":
            worker = self.health_probe() if self.health_probe is not None else None
            status = str(worker.get("status")) if worker else "ok"
            result = {
                "status": status,
                "component": "jason-runtime",
                "authority": "central-orchestrator",
            }
            if worker is not None:
                result["ticket_worker"] = dict(worker)
            if self.native_approval_readback is not None:
                result["native_approval"] = dict(self.native_approval_readback())
            if self.authority_grant_enrollment_readback is not None:
                result["authority_grant_enrollment"] = dict(self.authority_grant_enrollment_readback())
            if self.client_boundary_enrollment_readback is not None:
                result["client_boundary_enrollment"] = dict(self.client_boundary_enrollment_readback())
            if self.json_playbook_admin_enrollment_readback is not None:
                result["json_playbook_admin_enrollment"] = dict(self.json_playbook_admin_enrollment_readback())
            return HttpResponse(200 if status == "ok" else 503, result)

        if request_path != self.conversation_path:
            return HttpResponse(404, {"status": "rejected", "error_code": "not_found"})
        if verb != "POST":
            return HttpResponse(
                405,
                {"status": "rejected", "error_code": "method_not_allowed"},
            )

        content_type = self._header(headers, "content-type").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            return HttpResponse(
                415,
                {"status": "rejected", "error_code": "unsupported_media_type"},
            )
        if not body:
            return HttpResponse(400, {"status": "rejected", "error_code": "empty_body"})
        if len(body) > self.max_body_bytes:
            return HttpResponse(
                413,
                {"status": "rejected", "error_code": "request_too_large"},
            )

        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return HttpResponse(
                400,
                {"status": "rejected", "error_code": "invalid_json"},
            )
        if not isinstance(payload, Mapping):
            return HttpResponse(
                400,
                {"status": "rejected", "error_code": "json_object_required"},
            )

        # Teams carries notifications and signed, structured approval/review card
        # decisions only. Never forward free-form messages or vendor attachments
        # to the model-backed conversation or legacy document-extraction path.
        # The ingress still authenticates and validates every permitted callback.
        interaction = payload.get("interaction")
        if (not isinstance(interaction, Mapping)
                or not isinstance(interaction.get("kind"), str)
                or not interaction["kind"].strip()):
            return HttpResponse(400, {
                "status": "rejected", "error_code": "teams_structured_interaction_only"
            })

        # Application-layer Ed25519 authentication, replay checks, Teams identity
        # evidence validation and all Jason governance occur inside ingress.handle().
        result = dict(self.ingress.handle(payload))
        return HttpResponse(self._http_status(result), result)

    @staticmethod
    def _header(headers: Mapping[str, str], name: str) -> str:
        wanted = name.lower()
        for key, value in headers.items():
            if str(key).lower() == wanted:
                return str(value)
        return ""

    @staticmethod
    def _http_status(result: Mapping[str, Any]) -> int:
        status = str(result.get("status", "")).strip()
        error_code = str(result.get("error_code", "")).strip()
        if status == "completed":
            if (str(result.get("approval_id", "")).startswith("planapproval-")
                    and result.get("approval_status") == "approved"
                    and result.get("plan_status") == "queued" and result.get("executed") is False):
                return 202
            return 200
        if status == "duplicate":
            return 200
        if status == "clarification_required":
            return 200
        if status == "approval_required":
            return 202
        if (status == "approved" and str(result.get("approval_id", "")).startswith("planapproval-")
                and result.get("executed") is False):
            # The human decision is durably accepted; execution remains queued.
            return 202
        if status == "denied":
            return 403
        if status == "failed":
            return 500
        if status == "rejected":
            if error_code == "transport_authentication_failed":
                return 401
            if error_code == "replay_detected":
                return 409
            return 400
        # Unknown ingress result shapes fail closed and are not reflected as success.
        return 500
