"""Authenticated Grafana facade for OWNER-reviewed IT Glue MSA matching.

No direct IT Glue or Autotask mutation routes. The protected control
delegates to existing governed read connectors and canonical client-boundary
storage. Merely holding a Grafana editor session never grants write authority.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from http.server import BaseHTTPRequestHandler
from typing import Any, Callable
from urllib.parse import urlsplit, parse_qs

from jason_runtime.itglue_msa_mapping import GovernedMsaMapping, MsaMappingError


def make_handler(*, control: GovernedMsaMapping,
                 service_token: str,
                 allowed_owners: frozenset[str],
                 candidate_ids: tuple[int, ...] = (),
                 write_enabled: bool = False,
                 organization_search: Callable[[str], list[dict[str, Any]]] | None = None):
    # This service owns only READ credentials and a READ-ONLY canonical
    # client-boundary mount. No constructor option, inherited test fixture or
    # future environment variable may grant it a write-capable role.
    if write_enabled is not False:
        raise PermissionError("MSA_GRAFANA_READ_FACADE_NEVER_AUTHORIZES_WRITES")
    if not service_token or len(service_token) < 32:
        raise ValueError("MSA_CONTROL_EXACT_SERVICE_TOKEN_REQUIRED")
    if not allowed_owners or any(not str(x).strip() for x in allowed_owners):
        raise ValueError("MSA_CONTROL_OWNER_ALLOWLIST_REQUIRED")
    if any(x != x.casefold() for x in allowed_owners):
        raise ValueError("MSA_CONTROL_OWNER_ALLOWLIST_NOT_NORMALIZED")
    if len(candidate_ids) > 100 or any(type(x) is not int or x < 1 for x in candidate_ids):
        raise ValueError("MSA_CONTROL_CANDIDATE_SCOPE_INVALID")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # Never log identity headers, review tokens or raw provider records.

        def _reply(self, code: int, payload: dict[str, Any]):
            raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _actor(self):
            header = str(self.headers.get("Authorization") or "")
            if not header.lower().startswith("bearer "):
                raise PermissionError("MSA_CONTROL_SERVICE_TOKEN_REQUIRED")
            if not hmac.compare_digest(header[7:].strip(), service_token):
                raise PermissionError("MSA_CONTROL_SERVICE_CREDENTIAL_DENIED")
            actor = str(self.headers.get("X-Grafana-User") or "").strip().casefold()
            if not actor or actor not in allowed_owners:
                raise PermissionError("MSA_CONTROL_AUTHENTICATED_OWNER_REQUIRED")
            return actor

        def do_GET(self):
            try:
                actor = self._actor()
                request = urlsplit(self.path)
                control.audit.record("client_boundary.mapping.owner_read", {
                    "actor": actor,
                    "scope_sha256": hashlib.sha256(
                        ("GET " + request.path + "?" + request.query).encode()
                    ).hexdigest(),
                })
                query = parse_qs(request.query, keep_blank_values=True)
                path = request.path
                if path == "/itglue-msa/healthz":
                    self._reply(200, {"status": "ok", "write_enabled": write_enabled})
                elif path == "/itglue-msa/clients":
                    if set(query) - {"company_id", "name"}:
                        raise MsaMappingError("MSA_UNSUPPORTED_QUERY")
                    if (query.get("company_id", [""])[0] and query.get("name", [""])[0]):
                        raise MsaMappingError("MSA_AMBIGUOUS_COMPANY_SELECTOR")
                    if "company_id" in query and query["company_id"] != [""]:
                        if len(query["company_id"]) != 1:
                            raise MsaMappingError("MSA_COMPANY_ID_INVALID")
                        row = control.eligibility(query["company_id"][0])
                        current = control.boundaries.find_active_for_client(
                            client_id=str(row["company_id"]), provider="it_glue")
                        row["status"] = "mapped" if current else "unmapped"
                        row["mapped_itglue_id"] = current.external_tenant_id if current else None
                        rows = [row]
                    elif query.get("name", [""])[0]:
                        if len(query["name"]) != 1:
                            raise MsaMappingError("MSA_COMPANY_NAME_INVALID")
                        rows = control.search_eligible(query["name"][0])
                    else:
                        rows = control.list_eligible(candidate_ids)
                    for row in rows:
                        if "msa_contracts" in row:
                            row["credit_hold_review"] = (
                                "Autotask Status: Active"
                                if row.get("credit_hold_verification_source")
                                    == "autotask_company_status_udf"
                                and row.get("credit_hold_independently_verified") is True
                                else "Autotask Status: Unverified"
                            )
                            row["msa_contract_count"] = len(row["msa_contracts"])
                            row["msa_contract_label"] = ", ".join(
                                str(c["contract_id"]) for c in row["msa_contracts"])
                    self._reply(200, {"status": "ok", "clients": rows,
                                      "write_enabled": write_enabled})
                elif path == "/itglue-msa/organizations":
                    if not organization_search:
                        return self._reply(503, {"error": "organization_search_not_configured"})
                    if set(query) != {"name"} or len(query["name"]) != 1:
                        raise MsaMappingError("MSA_ORG_NAME_REQUIRED")
                    term = query["name"][0].strip()
                    results = organization_search(term) if term else []
                    self._reply(200, {"status": "ok", "organizations": results})
                else:
                    self._reply(404, {"error": "not_found"})
            except PermissionError:
                self._reply(403, {"error": "access_denied"})
            except (ValueError, MsaMappingError):
                self._reply(409, {"error": "invalid_or_ineligible_msa_selection"})
            except Exception:
                self._reply(503, {"error": "msa_control_unavailable"})

        def do_POST(self):
            route = urlsplit(self.path).path
            if route not in ("/itglue-msa/preview", "/itglue-msa/confirm"):
                return self._reply(404, {"error": "not_found"})
            try:
                actor = self._actor()
                if str(self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower() != "application/json":
                    return self._reply(415, {"error": "unsupported_media_type"})
                length = int(self.headers.get("Content-Length") or "0")
                if not 1 <= length <= 4096:
                    return self._reply(413, {"error": "invalid_body_length"})
                payload = json.loads(self.rfile.read(length))
                if not isinstance(payload, dict):
                    raise MsaMappingError("MSA_OBJECT_REQUIRED")
                if route == "/itglue-msa/preview":
                    if set(payload) != {"company_id", "itglue_org_id"}:
                        raise MsaMappingError("MSA_EXACT_PREVIEW_FIELDS_REQUIRED")
                    result = control.preview(actor=actor, **payload)
                    control.audit.record("client_boundary.mapping.preview_read", {
                        "actor": actor, "scope_sha256": result["scope_sha256"],
                        "company_id": result["company_id"],
                        "itglue_org_id": result["itglue_org_id"],
                    })
                    return self._reply(200, result)
                # No direct write path exists in this façade, even if an
                # authenticated caller supplies a valid signed plan reference.
                # The existing runtime's canonical J-102 action is the only
                # permitted place to insert a client-boundary row.
                return self._reply(403, {"error": "mapping_activation_not_approved"})
            except PermissionError:
                self._reply(403, {"error": "access_denied"})
            except (MsaMappingError, ValueError, LookupError, json.JSONDecodeError):
                self._reply(409, {"error": "invalid_or_stale_msa_match"})
            except Exception:
                self._reply(503, {"error": "msa_control_unavailable"})

    return Handler
