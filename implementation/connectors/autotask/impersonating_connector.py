from __future__ import annotations

import base64
import binascii
import json
import os
from dataclasses import dataclass, replace
from typing import Any, Mapping, Protocol

from connectors.core.connector_base import PreparedRequest
from connectors.core.contracts import ConnectorRequest

from .connector import AutotaskConnector
from .dynamic_schema_read import (
    dynamic_generic_entity_eligible,
    proven_queryable_fields,
    restricted_contract_id,
    restricted_contract_visible_fields,
)
from .operations import APPROVED_AUTOTASK_ENTITIES


class TrustedPrincipalBindingResolver(Protocol):
    def find_active_by_jason_identity(self, *, jason_identity_id: str): ...


AUTOTASK_REQUESTER_AUTH_MODE_ENV = "JASON_AUTOTASK_REQUESTER_AUTH_MODE"
AUTOTASK_AUTH_MODE_IMPERSONATED = "impersonated"
AUTOTASK_AUTH_MODE_JASON_MANAGED = "jason_managed"
_ALLOWED_AUTOTASK_REQUESTER_AUTH_MODES = frozenset(
    {
        AUTOTASK_AUTH_MODE_IMPERSONATED,
        AUTOTASK_AUTH_MODE_JASON_MANAGED,
    }
)

# Restrict provider-native requester impersonation to canonical provider
# operations whose Autotask entities are documented as supporting
# impersonation/query security. The temporary Jason-managed mode below does not
# add this header and relies on the already-proven Jason authority context plus
# information-release authorization instead.
_IMPERSONATED_READ_OPERATIONS = frozenset(
    {
        "autotask.company.get",
        "autotask.company.search",
        "autotask.ticket.get",
        "autotask.ticket.search",
        "autotask.ticket.count",
    }
)


def verify_review_resource(payload: Mapping, constraints: Mapping[str, str], email: str) -> None:
    """Only narrow an existing authenticated mapping. Never select a user by supplied ID."""
    rows = payload.get("items")
    row = rows[0] if isinstance(rows, list) and len(rows) == 1 else None
    if (not isinstance(row, Mapping) or row.get("isActive") is not True
            or type(row.get("id")) is not int or str(row["id"]) != constraints["parity_resource_id"]
            or str(row.get("email") or "").strip().casefold() != email.strip().casefold()
            or type(row.get("licenseType")) is not int or row["licenseType"] not in {1, 2, 4}
            or payload.get("pageDetails", {}).get("nextPageUrl")
            or ("parity_user_type" in constraints and (
                type(row.get("userType")) is not int or str(row["userType"]) != constraints["parity_user_type"]))):
        raise PermissionError("AUTOTASK_REVIEW_REQUESTER_MISMATCH")


def autotask_requester_authorization_mode() -> str:
    """Return the explicit Autotask requester-authorization mode.

    Jason-managed authorization is the temporary production default while the
    provider-native impersonation path is blocked by an Autotask HTTP 500. The
    legacy impersonated path remains available for bounded diagnostics and
    rollback. Unknown values fail closed before a provider request is prepared.
    """

    mode = os.getenv(
        AUTOTASK_REQUESTER_AUTH_MODE_ENV,
        AUTOTASK_AUTH_MODE_JASON_MANAGED,
    ).strip().casefold()
    if mode not in _ALLOWED_AUTOTASK_REQUESTER_AUTH_MODES:
        raise RuntimeError("AUTOTASK_REQUESTER_AUTH_MODE_INVALID")
    return mode


@dataclass(frozen=True, slots=True)
class AutotaskImpersonationEvidence:
    applied: bool
    basis: str | None = None


class AutotaskImpersonatingConnector(AutotaskConnector):
    """Execute Autotask reads with an explicit requester-authorization mode.

    Autotask REST authentication always uses the dedicated API-only integration
    account. In ``impersonated`` mode, supported read entities resolve the
    already-authenticated Jason principal through the durable Microsoft binding,
    map that trusted email to exactly one Autotask Resource, and supply
    Autotask's ``ImpersonationResourceId`` header.

    In ``jason_managed`` read mode the provider request is intentionally
    executed only as the API service account. Requester authorization and
    release remain separate and are enforced by Jason's identity/authority,
    Central Orchestrator, and information-release boundary. This mode does not
    grant provider writes or bypass Jason authorization.

    Autotask environments may allow Ticket Query while denying the direct
    Ticket GET route. Jason therefore implements canonical ``ticket.read`` as a
    bounded exact query. Numeric identifiers query ``id``; human Autotask
    ticket numbers query ``ticketNumber``. The outward provider capability
    remains ``autotask.ticket.get`` so the canonical governance contract does
    not change while the provider transport uses the proven read-only query
    path.

    Autotask ticket status is a tenant picklist backed by an integer value. A
    conversational selector such as ``New`` must therefore be resolved against
    the live Tickets entityInformation/fields metadata before it is sent in a
    query. Numeric status values remain pass-through and do not require the
    metadata lookup. Unknown or ambiguous labels fail closed before the ticket
    query.
    """

    def __init__(self, *, bindings: TrustedPrincipalBindingResolver | None = None, **kwargs) -> None:
        super().__init__(**kwargs)
        self._bindings = bindings

    def _trusted_email(self, request: ConnectorRequest) -> str | None:
        if self._bindings is None:
            return None
        binding = self._bindings.find_active_by_jason_identity(
            jason_identity_id=request.context.principal_id
        )
        if binding is None:
            return None
        email = str(getattr(binding, "email_address", "") or "").strip().casefold()
        return email or None

    @staticmethod
    def _api_root(prepared: PreparedRequest) -> str:
        operation = str(prepared.audit_operation or "")
        if not operation or not prepared.url.endswith(operation):
            raise RuntimeError("Autotask prepared request did not expose a bounded API operation")
        return prepared.url[: -len(operation)].rstrip("/")

    @staticmethod
    def _ticket_read_search_value(value: Any) -> tuple[str, Any]:
        if value is None or isinstance(value, bool):
            raise ValueError("ticket_id must be a positive numeric id or ticket number")

        if isinstance(value, int):
            if value < 1:
                raise ValueError("ticket_id must be a positive numeric id or ticket number")
            return "id", value

        text = str(value).strip()
        if not text:
            raise ValueError("ticket_id must be a positive numeric id or ticket number")

        try:
            numeric = int(text)
        except ValueError:
            return "ticketNumber", text

        if numeric < 1:
            raise ValueError("ticket_id must be a positive numeric id or ticket number")
        return "id", numeric

    def _prepare_ticket_read_as_query(
        self,
        *,
        request: ConnectorRequest,
        credentials: Mapping[str, str],
    ) -> PreparedRequest:
        field, value = self._ticket_read_search_value(
            request.arguments.get("ticket_id")
        )
        search = json.dumps(
            {
                "MaxRecords": 2,
                "filter": [
                    {
                        "op": "eq",
                        "field": field,
                        "value": value,
                    }
                ],
            },
            separators=(",", ":"),
            sort_keys=True,
        )
        query_request = ConnectorRequest(
            context=replace(
                request.context,
                capability="autotask.ticket.search",
            ),
            arguments={"search": search},
        )
        return super().prepare_request(query_request, credentials)

    @staticmethod
    def _status_picklist_values(payload: Mapping[str, Any]) -> list[Mapping[str, Any]]:
        fields = payload.get("fields")
        if not isinstance(fields, list):
            item = payload.get("item")
            if isinstance(item, Mapping):
                fields = item.get("fields")
        if not isinstance(fields, list):
            raise ValueError("AUTOTASK_TICKET_STATUS_METADATA_INVALID")

        status_fields = [
            field
            for field in fields
            if isinstance(field, Mapping)
            and str(field.get("name") or "").strip().casefold() == "status"
        ]
        if len(status_fields) != 1:
            raise ValueError("AUTOTASK_TICKET_STATUS_METADATA_INVALID")

        picklist_values = status_fields[0].get("picklistValues")
        if not isinstance(picklist_values, list):
            raise ValueError("AUTOTASK_TICKET_STATUS_METADATA_INVALID")

        return [item for item in picklist_values if isinstance(item, Mapping)]

    def _resolve_ticket_status_label(
        self,
        *,
        prepared: PreparedRequest,
        label: str,
    ) -> int:
        normalized = label.strip().casefold()
        if not normalized:
            raise ValueError("AUTOTASK_TICKET_STATUS_LABEL_REQUIRED")

        payload = self._transport.request(
            method="GET",
            url=f"{self._api_root(prepared)}/V1.0/Tickets/entityInformation/fields",
            headers=prepared.headers,
            params=None,
            timeout_seconds=prepared.timeout_seconds,
        )
        if not isinstance(payload, Mapping):
            raise ValueError("AUTOTASK_TICKET_STATUS_METADATA_INVALID")

        matches: list[int] = []
        for item in self._status_picklist_values(payload):
            candidate = str(item.get("label") or "").strip().casefold()
            if candidate != normalized:
                continue
            try:
                value = int(item.get("value"))
            except (TypeError, ValueError):
                continue
            matches.append(value)

        unique = sorted(set(matches))
        if len(unique) != 1:
            raise ValueError("AUTOTASK_TICKET_STATUS_LABEL_NOT_UNIQUE")
        return unique[0]

    def _resolve_ticket_queue_label(
        self,
        *,
        prepared: PreparedRequest,
        label: str,
    ) -> int:
        normalized = label.strip().casefold()
        if not normalized:
            raise ValueError("AUTOTASK_TICKET_QUEUE_LABEL_REQUIRED")

        payload = self._transport.request(
            method="GET",
            url=f"{self._api_root(prepared)}/V1.0/Tickets/entityInformation/fields",
            headers=prepared.headers,
            params=None,
            timeout_seconds=prepared.timeout_seconds,
        )
        if not isinstance(payload, Mapping):
            raise ValueError("AUTOTASK_TICKET_QUEUE_METADATA_INVALID")
        fields = payload.get("fields")
        if not isinstance(fields, list):
            item = payload.get("item")
            if isinstance(item, Mapping):
                fields = item.get("fields")
        if not isinstance(fields, list):
            raise ValueError("AUTOTASK_TICKET_QUEUE_METADATA_INVALID")
        queue_fields = [
            field
            for field in fields
            if isinstance(field, Mapping)
            and str(field.get("name") or "").strip().casefold() == "queueid"
        ]
        if len(queue_fields) != 1:
            raise ValueError("AUTOTASK_TICKET_QUEUE_METADATA_INVALID")
        values = queue_fields[0].get("picklistValues")
        if not isinstance(values, list):
            raise ValueError("AUTOTASK_TICKET_QUEUE_METADATA_INVALID")
        matches = []
        for item in values:
            if not isinstance(item, Mapping):
                continue
            if str(item.get("label") or "").strip().casefold() != normalized:
                continue
            try:
                matches.append(int(item.get("value")))
            except (TypeError, ValueError):
                continue
        unique = sorted(set(matches))
        if len(unique) != 1:
            raise ValueError("AUTOTASK_TICKET_QUEUE_LABEL_NOT_UNIQUE")
        return unique[0]

    def _resolve_open_ticket_terminal_status_ids(
        self,
        *,
        prepared: PreparedRequest,
    ) -> tuple[int, ...]:
        """Resolve terminal ticket statuses from live Autotask metadata.

        The canonical layer uses an internal jason_open operator for the
        semantic intent open/unresolved. This method converts that intent to a
        bounded set of provider-supported noteq clauses. The internal operator
        never reaches Autotask.
        """
        payload = self._transport.request(
            method="GET",
            url=f"{self._api_root(prepared)}/V1.0/Tickets/entityInformation/fields",
            headers=prepared.headers,
            params=None,
            timeout_seconds=prepared.timeout_seconds,
        )
        if not isinstance(payload, Mapping):
            raise ValueError("AUTOTASK_TICKET_STATUS_METADATA_INVALID")

        terminal_labels = {
            "complete",
            "completed",
            "closed",
            "cancelled",
            "canceled",
        }
        values: set[int] = set()
        for item in self._status_picklist_values(payload):
            label = str(item.get("label") or "").strip().casefold()
            if label not in terminal_labels:
                continue
            try:
                values.add(int(item.get("value")))
            except (TypeError, ValueError):
                continue

        if not values:
            raise ValueError("AUTOTASK_TICKET_TERMINAL_STATUS_NOT_FOUND")
        return tuple(sorted(values))

    def _resolve_ticket_search_status(
        self,
        *,
        prepared: PreparedRequest,
    ) -> PreparedRequest:
        if not isinstance(prepared.params, Mapping):
            return prepared
        raw_search = prepared.params.get("search")
        if not isinstance(raw_search, str) or not raw_search.strip():
            return prepared

        try:
            search = json.loads(raw_search)
        except ValueError:
            return prepared
        if not isinstance(search, Mapping):
            return prepared

        raw_filters = search.get("filter")
        if not isinstance(raw_filters, list):
            return prepared

        filters: list[Any] = []
        changed = False
        for raw_clause in raw_filters:
            if not isinstance(raw_clause, Mapping):
                filters.append(raw_clause)
                continue

            clause = dict(raw_clause)
            field_name = str(clause.get("field") or "").strip().casefold()
            operator = str(clause.get("op") or "").strip().casefold()

            if field_name == "status" and operator == "jason_open":
                semantic = str(clause.get("value") or "").strip().casefold()
                if semantic not in {"open", "unresolved"}:
                    raise ValueError("AUTOTASK_TICKET_OPEN_STATUS_INTENT_INVALID")
                for status_id in self._resolve_open_ticket_terminal_status_ids(
                    prepared=prepared
                ):
                    filters.append(
                        {"op": "noteq", "field": "status", "value": status_id}
                    )
                changed = True
                continue

            if field_name == "status" and operator == "eq":
                value = clause.get("value")
                if isinstance(value, bool):
                    raise ValueError("AUTOTASK_TICKET_STATUS_VALUE_INVALID")
                if isinstance(value, int):
                    filters.append(clause)
                    continue

                text = str(value or "").strip()
                if not text:
                    raise ValueError("AUTOTASK_TICKET_STATUS_VALUE_INVALID")
                try:
                    clause["value"] = int(text)
                except ValueError:
                    clause["value"] = self._resolve_ticket_status_label(
                        prepared=prepared,
                        label=text,
                    )
                changed = True

            if field_name == "queueid" and operator == "eq":
                value = clause.get("value")
                if isinstance(value, bool):
                    raise ValueError("AUTOTASK_TICKET_QUEUE_VALUE_INVALID")
                if isinstance(value, int):
                    filters.append(clause)
                    continue
                text = str(value or "").strip()
                if not text:
                    raise ValueError("AUTOTASK_TICKET_QUEUE_VALUE_INVALID")
                try:
                    clause["value"] = int(text)
                except ValueError:
                    clause["value"] = self._resolve_ticket_queue_label(
                        prepared=prepared,
                        label=text,
                    )
                changed = True

            filters.append(clause)

        if not changed:
            return prepared

        normalized_search = dict(search)
        normalized_search["filter"] = filters
        params = dict(prepared.params)
        params["search"] = json.dumps(
            normalized_search,
            separators=(",", ":"),
            sort_keys=True,
        )
        return PreparedRequest(
            method=prepared.method,
            url=prepared.url,
            headers=prepared.headers,
            params=params,
            json=prepared.json,
            timeout_seconds=prepared.timeout_seconds,
            audit_operation=prepared.audit_operation,
        )

    def _resolve_impersonation_resource_id(
        self,
        *,
        prepared: PreparedRequest,
        email: str,
        constraints: Mapping[str, str] | None = None,
    ) -> int:
        search = json.dumps(
            {
                "MaxRecords": 2,
                "filter": [
                    {
                        "op": "eq",
                        "field": "email",
                        "value": email,
                    }
                ],
            },
            separators=(",", ":"),
            sort_keys=True,
        )
        payload = self._transport.request(
            method="GET",
            url=f"{self._api_root(prepared)}/V1.0/Resources/query",
            headers=prepared.headers,
            params={"search": search},
            timeout_seconds=prepared.timeout_seconds,
        )
        raw_items = payload.get("items") if isinstance(payload, Mapping) else None
        if not isinstance(raw_items, list):
            raise PermissionError("AUTOTASK_REQUESTER_RESOURCE_LOOKUP_INVALID")

        if constraints and "parity_resource_id" in constraints:
            verify_review_resource(payload, constraints, email)

        matches: list[int] = []
        for item in raw_items:
            if not isinstance(item, Mapping):
                continue
            candidate_email = str(item.get("email") or "").strip().casefold()
            if candidate_email != email:
                continue
            active = item.get("isActive")
            if active is False or active == 0:
                continue
            try:
                resource_id = int(item.get("id"))
            except (TypeError, ValueError):
                continue
            if resource_id > 0:
                matches.append(resource_id)

        if len(set(matches)) != 1:
            raise PermissionError("AUTOTASK_REQUESTER_RESOURCE_NOT_UNIQUE")
        return matches[0]

    _ATTACHMENT_READ_OPERATIONS = frozenset({
        "autotask.ticket.attachments.list",
        "autotask.ticket.attachment.get",
        "autotask.ticket.attachment.content.get",
    })

    def _verify_attachment_ticket_company(self, request: ConnectorRequest) -> None:
        if request.context.capability not in self._ATTACHMENT_READ_OPERATIONS:
            return
        try:
            expected_company = int(request.arguments.get("company_id"))
            ticket_id = int(request.arguments.get("ticket_id"))
        except (TypeError, ValueError) as exc:
            raise PermissionError("AUTOTASK_ATTACHMENT_SCOPE_INVALID") from exc
        if expected_company < 1 or ticket_id < 1:
            raise PermissionError("AUTOTASK_ATTACHMENT_SCOPE_INVALID")
        credentials = self._secrets.resolve(self.logical_secret, request.context)
        ticket_request = ConnectorRequest(
            context=replace(request.context, capability="autotask.ticket.get"),
            arguments={"ticket_id": ticket_id},
        )
        prepared = self._prepare_ticket_read_as_query(
            request=ticket_request, credentials=credentials
        )
        observed = self._transport.request(
            method=prepared.method, url=prepared.url, headers=prepared.headers,
            params=prepared.params, json=prepared.json,
            timeout_seconds=prepared.timeout_seconds,
        )
        items = observed.get("items") if isinstance(observed, Mapping) else None
        if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], Mapping):
            raise PermissionError("AUTOTASK_ATTACHMENT_TICKET_NOT_UNIQUE")
        try:
            observed_ticket = int(items[0].get("id"))
            observed_company = int(items[0].get("companyID"))
        except (TypeError, ValueError) as exc:
            raise PermissionError("AUTOTASK_ATTACHMENT_TICKET_SCOPE_INVALID") from exc
        if observed_ticket != ticket_id or observed_company != expected_company:
            raise PermissionError("AUTOTASK_ATTACHMENT_TICKET_COMPANY_MISMATCH")

    def _verify_time_entry_ticket_company(self, request: ConnectorRequest) -> None:
        """Prove exact ticket/company before a privileged labor query.

        A matching caller-supplied company_id is not evidence that ticket_id
        belongs to that company. The provider ticket record must corroborate it.
        The result is never released or cached as a labor entry.
        """
        if request.context.capability != "autotask.entity.query" or (
            request.arguments.get("entity") != "TimeEntries"
        ):
            return
        ticket_id = request.arguments.get("ticket_id")
        company_id = request.arguments.get("company_id")
        if type(ticket_id) is not int or ticket_id < 1 or (
            type(company_id) is not int or company_id < 1
        ):
            raise PermissionError("AUTOTASK_TIME_ENTRY_SCOPE_INVALID")
        if str(request.context.client_id or "") != str(company_id):
            raise PermissionError("AUTOTASK_TIME_ENTRY_REQUESTER_CLIENT_SCOPE_MISMATCH")
        credentials = self._secrets.resolve(self.logical_secret, request.context)
        ticket_request = ConnectorRequest(
            context=replace(request.context, capability="autotask.ticket.get"),
            arguments={"ticket_id": ticket_id},
        )
        prepared = self._prepare_ticket_read_as_query(
            request=ticket_request, credentials=credentials
        )
        observed = self._transport.request(
            method=prepared.method, url=prepared.url, headers=prepared.headers,
            params=prepared.params, json=prepared.json,
            timeout_seconds=prepared.timeout_seconds,
        )
        rows = observed.get("items") if isinstance(observed, Mapping) else None
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], Mapping):
            raise PermissionError("AUTOTASK_TIME_ENTRY_TICKET_NOT_UNIQUE")
        record = rows[0]
        try:
            verified_id = int(record.get("id"))
            verified_company = int(record.get("companyID"))
        except (ValueError, TypeError) as exc:
            raise PermissionError("AUTOTASK_TIME_ENTRY_SCOPE_INVALID") from exc
        if verified_id != ticket_id or verified_company != company_id:
            raise PermissionError("AUTOTASK_TIME_ENTRY_COMPANY_MISMATCH")

    @staticmethod
    def _verify_time_entry_result_scope(request: ConnectorRequest, result):
        if request.context.capability != "autotask.entity.query" or (
            request.arguments.get("entity") != "TimeEntries"
        ):
            return result
        data = result.data
        items = data.get("items") if isinstance(data, Mapping) else None
        if not isinstance(items, list):
            raise PermissionError("AUTOTASK_TIME_ENTRY_RESPONSE_INVALID")
        ticket_id = request.arguments["ticket_id"]
        for item in items:
            if not isinstance(item, Mapping) or (
                type(item.get("ticketID")) is not int or item["ticketID"] != ticket_id
            ):
                raise PermissionError("AUTOTASK_TIME_ENTRY_RESPONSE_SCOPE_MISMATCH")
        return result

    @staticmethod
    def _sanitize_attachment_metadata(payload: Any) -> Any:
        if isinstance(payload, Mapping):
            return {
                str(key): AutotaskImpersonatingConnector._sanitize_attachment_metadata(value)
                for key, value in payload.items()
                if str(key) != "data"
            }
        if isinstance(payload, list):
            return [AutotaskImpersonatingConnector._sanitize_attachment_metadata(value) for value in payload]
        return payload

    def _verify_restricted_contract_parent(
        self, *, contract_id: int, root: str, kwargs: Mapping[str, Any],
    ) -> None:
        """Require a unique readable parent through this same API identity."""
        # This is a provider-account preflight, not a substitute for
        # requester information-release authorization in the orchestrator.
        payload = self._transport.request(
            url=f"{root}/V1.0/Contracts/query",
            params={"search": json.dumps({
                "MaxRecords": 2,
                "filter": [{"field": "id", "op": "eq", "value": contract_id}],
                "IncludeFields": ["id", "companyID"],
            })},
            **{k: v for k, v in kwargs.items() if k != "params"},
        )
        rows = payload.get("items") if isinstance(payload, Mapping) else None
        if (not isinstance(rows, list) or len(rows) != 1
                or not isinstance(rows[0], Mapping)
                or type(rows[0].get("id")) is not int
                or rows[0]["id"] != contract_id
                or type(rows[0].get("companyID")) is not int
                or rows[0]["companyID"] < 1):
            raise PermissionError("AUTOTASK_RESTRICTED_CONTRACT_PARENT_UNVERIFIED")

    @staticmethod
    def _verify_restricted_contract_rows(request: ConnectorRequest, result):
        """Deny any unscoped or cross-contract child row before disclosure."""
        if request.arguments.get("jason_dynamic_schema_read") is not True:
            return result
        entity = request.arguments.get("entity")
        if entity not in {"ContractServices", "ContractServiceUnits",
                          "ContractServiceBundles", "ContractServiceBundleUnits"}:
            return result
        search = json.loads(request.arguments["search"])
        parent = restricted_contract_id(
            entity=entity,
            info={"canQuery": True, "userAccessForQuery": "Restricted"},
            query=search,
        )
        if parent is None:
            return result  # All-access queries keep their existing behavior.
        rows = result.data.get("items") if isinstance(result.data, Mapping) else None
        if not isinstance(rows, list) or any(
            not isinstance(row, Mapping)
            or type(row.get("id")) is not int
            or type(row.get("contractID")) is not int
            or row["contractID"] != parent
            for row in rows
        ):
            raise PermissionError("AUTOTASK_RESTRICTED_CONTRACT_ROW_SCOPE_MISMATCH")
        # This conditional path is for dependency inventory, not customer
        # pricing/cost data. Redact even when the provider ignores projection.
        allowed = restricted_contract_visible_fields(entity)
        projected = [{k: v for k, v in row.items() if k in allowed} for row in rows]
        return type(result)(
            capability=result.capability, provider=result.provider,
            data={**result.data, "items": projected},
            evidence_ids=result.evidence_ids, warnings=result.warnings,
        )

    def _verify_dynamic_schema_query(
        self,
        *,
        request: ConnectorRequest,
        prepared: PreparedRequest,
    ) -> None:
        """Require actual provider query rights and field schema on EVERY read.

        The v13 dynamic route may never trust a public entity name, a cached
        schema result, an injected path or a client-supplied query string.
        Source authorization and JKD-001 still happen in the orchestrator.
        """
        entity = request.arguments.get("entity")
        if not dynamic_generic_entity_eligible(entity):
            raise PermissionError("AUTOTASK_DYNAMIC_ENTITY_NOT_ELIGIBLE")
        context = request.context
        if (request.arguments.get("jason_dynamic_schema_read") is not True
                or context.mode != "observe"
                or context.organization_id != "aot"
                or context.client_id is not None
                or not context.principal_id.startswith("person-")
                or autotask_requester_authorization_mode()
                    != AUTOTASK_AUTH_MODE_JASON_MANAGED
                or request.context.capability != "autotask.entity.query"
                or prepared.method != "GET"
                or not prepared.url.endswith("/V1.0/" + entity + "/query")):
            raise PermissionError("AUTOTASK_DYNAMIC_INTERNAL_READ_AUTHORITY_REQUIRED")
        params = prepared.params
        raw = params.get("search") if isinstance(params, Mapping) else None
        if not isinstance(raw, str):
            raise PermissionError("AUTOTASK_DYNAMIC_QUERY_REQUIRED")
        try:
            search = json.loads(raw)
        except ValueError as exc:
            raise PermissionError("AUTOTASK_DYNAMIC_QUERY_INVALID") from exc
        if not isinstance(search, Mapping):
            raise PermissionError("AUTOTASK_DYNAMIC_QUERY_INVALID")
        root = self._api_root(prepared)
        kwargs = {
            "method": "GET",
            "headers": prepared.headers,
            "params": None,
            "timeout_seconds": prepared.timeout_seconds,
        }
        info = self._transport.request(
            url=f"{root}/V1.0/{entity}/entityInformation", **kwargs
        )
        if not isinstance(info, Mapping):
            raise PermissionError("AUTOTASK_DYNAMIC_SCHEMA_UNVERIFIED")
        # An API account may legitimately have no query access even if its
        # entity is publicly documented; stop before GET /query in that case.
        actual = info.get("info", info)
        # The live schema `name` is singular (ActionType, Appointment)
        # although this entity's canonical REST URL uses plural spelling.
        # The GET URL is source-bound above, and schema capability/access
        # proof is authoritative for that exact endpoint.
        metadata_name = actual.get("name") if isinstance(actual, Mapping) else None
        if (not isinstance(metadata_name, str)
                or not metadata_name
                or len(metadata_name) > 80
                or not metadata_name[0].isalpha()
                or not metadata_name.isalnum()
                or actual.get("canQuery") is not True
                or (actual.get("userAccessForQuery") != "All"
                    and restricted_contract_id(
                        entity=entity, info=actual, query=search,
                    ) is None)):
            raise PermissionError("AUTOTASK_DYNAMIC_PROVIDER_QUERY_NOT_AUTHORIZED")
        restricted_parent = restricted_contract_id(
            entity=entity, info=actual, query=search,
        )
        if restricted_parent is not None:
            self._verify_restricted_contract_parent(
                contract_id=restricted_parent, root=root, kwargs=kwargs,
            )
        fields = self._transport.request(
            url=f"{root}/V1.0/{entity}/entityInformation/fields", **kwargs
        )
        if not isinstance(fields, Mapping):
            raise PermissionError("AUTOTASK_DYNAMIC_FIELD_SCHEMA_UNVERIFIED")
        proven_queryable_fields(
            entity=entity, entity_metadata=info,
            field_metadata=fields, query=search,
        )

    @staticmethod
    def _project_dynamic_selection(request: ConnectorRequest, result):
        """Do not release unexpected full fields if API ignored IncludeFields."""
        if request.arguments.get("jason_dynamic_schema_read") is not True:
            return result
        search = json.loads(request.arguments["search"])
        names = search.get("IncludeFields")
        if names is None:
            return result
        data = result.data
        items = data.get("items") if isinstance(data, Mapping) else None
        if not isinstance(items, list) or len(items) > 500:
            raise PermissionError("AUTOTASK_DYNAMIC_SELECTED_RESPONSE_INVALID")
        if any(not isinstance(i, Mapping) or "id" not in i for i in items):
            raise PermissionError("AUTOTASK_DYNAMIC_SELECTED_RESPONSE_INVALID")
        keep = frozenset(names)
        projected = [{k: v for k, v in item.items() if k in keep} for item in items]
        return type(result)(
            capability=result.capability, provider=result.provider,
            data={**data, "items": projected},
            evidence_ids=result.evidence_ids, warnings=result.warnings,
        )

    @staticmethod
    def _verify_generic_exact_entity_result(request: ConnectorRequest, result):
        """Prevent a provider query fallback from returning a different record."""
        expected = request.arguments.get("jason_exact_entity_read_id")
        if expected is None:
            return result
        if request.context.capability != "autotask.entity.query":
            raise PermissionError("AUTOTASK_EXACT_ENTITY_CAPABILITY_INVALID")
        if type(expected) is not int or expected < 1:
            raise PermissionError("AUTOTASK_EXACT_ENTITY_ID_INVALID")
        payload = result.data
        items = payload.get("items") if isinstance(payload, Mapping) else None
        if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], Mapping):
            raise PermissionError("AUTOTASK_EXACT_ENTITY_NOT_UNIQUE")
        found = items[0].get("id")
        if isinstance(found, bool) or not isinstance(found, (int, str)):
            raise PermissionError("AUTOTASK_EXACT_ENTITY_ID_MISMATCH")
        try:
            same = int(found) == expected
        except (TypeError, ValueError):
            same = False
        if not same:
            raise PermissionError("AUTOTASK_EXACT_ENTITY_ID_MISMATCH")
        return result

    def execute(self, request: ConnectorRequest):
        if request.context.capability == "autotask.entity.query" and (
            request.arguments.get("entity") == "TimeEntries"
        ):
            self._verify_time_entry_ticket_company(request)
            return self._verify_time_entry_result_scope(
                request, super().execute(request)
            )
        if request.context.capability not in self._ATTACHMENT_READ_OPERATIONS:
            result = self._project_dynamic_selection(request, super().execute(request))
            result = self._verify_restricted_contract_rows(request, result)
            return self._verify_generic_exact_entity_result(request, result)
        self._verify_attachment_ticket_company(request)
        result = super().execute(request)
        if request.context.capability != "autotask.ticket.attachment.content.get":
            return type(result)(
                capability=result.capability, provider=result.provider,
                data=self._sanitize_attachment_metadata(result.data),
                evidence_ids=result.evidence_ids, warnings=result.warnings,
            )
        data = result.data
        raw = data.get("data") if isinstance(data, Mapping) else None
        if raw is None and isinstance(data, Mapping) and isinstance(data.get("item"), Mapping):
            raw = data["item"].get("data")
        if raw is None and isinstance(data, Mapping):
            items = data.get("items")
            if isinstance(items, list):
                exact = [item for item in items if isinstance(item, Mapping)]
                if len(exact) != 1:
                    raise ValueError("AUTOTASK_ATTACHMENT_CONTENT_NOT_UNIQUE")
                raw = exact[0].get("data")
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("AUTOTASK_ATTACHMENT_CONTENT_MISSING")
        try:
            decoded = base64.b64decode(raw, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("AUTOTASK_ATTACHMENT_CONTENT_INVALID_BASE64") from exc
        max_bytes = int(request.arguments.get("max_bytes", 6_000_000))
        if len(decoded) > max_bytes:
            raise ValueError("AUTOTASK_ATTACHMENT_CONTENT_EXCEEDS_BOUND")
        return result

    def prepare_request(
        self,
        request: ConnectorRequest,
        credentials: Mapping[str, str],
    ) -> PreparedRequest:
        mode = autotask_requester_authorization_mode()

        if request.context.capability == "autotask.ticket.get":
            prepared = self._prepare_ticket_read_as_query(
                request=request,
                credentials=credentials,
            )
        else:
            prepared = super().prepare_request(request, credentials)

        if request.context.capability == "autotask.entity.query":
            entity = request.arguments.get("entity")
            if request.arguments.get("jason_dynamic_schema_read") is True:
                self._verify_dynamic_schema_query(
                    request=request, prepared=prepared,
                )
            elif (isinstance(entity, str)
                  and dynamic_generic_entity_eligible(entity)
                  and entity not in APPROVED_AUTOTASK_ENTITIES):
                # Do not permit lower-level connector callers to skip the
                # canonical schema-governed query adapter with raw JSON.
                raise PermissionError("AUTOTASK_DYNAMIC_CANONICAL_SELECTOR_REQUIRED")

        if request.context.capability in {
            "autotask.ticket.search",
            "autotask.ticket.count",
        }:
            prepared = self._resolve_ticket_search_status(prepared=prepared)

        if (request.context.capability == "autotask.entity.query"
                and request.arguments.get("entity") == "TimeEntries"):
            # Provider-native impersonation on GET is NOT proof of read security.
            # The operator may enable only after observed positive/negative
            # authorization tests against the exact production entity.
            if (mode != AUTOTASK_AUTH_MODE_IMPERSONATED
                    or os.getenv("JASON_AUTOTASK_TIME_ENTRY_NATIVE_READ_PROVEN", "") != "verified"):
                raise PermissionError("AUTOTASK_TIME_ENTRY_REQUESTER_PERMISSION_NOT_PROVEN")
        if mode == AUTOTASK_AUTH_MODE_JASON_MANAGED:
            return prepared

        is_native_labor_read = (request.context.capability == "autotask.entity.query"
            and request.arguments.get("entity") == "TimeEntries")
        if request.context.capability not in _IMPERSONATED_READ_OPERATIONS and not is_native_labor_read:
            return prepared

        email = self._trusted_email(request)
        if email is None:
            raise PermissionError("AUTOTASK_TRUSTED_PRINCIPAL_BINDING_REQUIRED")

        constraints = request.context.principal_attributes
        if "parity_resource_id" in constraints:
            resource_id = self._resolve_impersonation_resource_id(
                prepared=prepared, email=email, constraints=constraints,
            )
        else:
            # Preserve the original lookup contract for existing read controls.
            resource_id = self._resolve_impersonation_resource_id(
                prepared=prepared, email=email,
            )
        headers = dict(prepared.headers)
        headers["ImpersonationResourceId"] = str(resource_id)
        return PreparedRequest(
            method=prepared.method,
            url=prepared.url,
            headers=headers,
            params=prepared.params,
            json=prepared.json,
            timeout_seconds=prepared.timeout_seconds,
            audit_operation=prepared.audit_operation,
        )


def autotask_operation_is_requester_impersonated(operation: str) -> bool:
    return (
        autotask_requester_authorization_mode() == AUTOTASK_AUTH_MODE_IMPERSONATED
        and str(operation).strip() in _IMPERSONATED_READ_OPERATIONS
    )
