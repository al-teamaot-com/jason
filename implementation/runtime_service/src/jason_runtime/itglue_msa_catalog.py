"""Thin read-only catalog over the EXISTING Autotask and IT Glue connectors.

Never contacts a vendor through a new raw API client, stores credentials, or
returns contract descriptions or private organization records to Grafana.
Use only under the authenticated Owner-only mapping control service.
"""
from __future__ import annotations

import json
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from connectors.core.contracts import Connector, ConnectorContext, ConnectorRequest, AuditSink, HttpTransport
from connectors.core.openbao_secrets import OpenBaoSecretResolver, DEFAULT_FIELDS, DEFAULT_MAPPINGS
from connectors.autotask.connector import AutotaskConnector
from connectors.it_glue.connector import ItGlueConnector
from jason_runtime.itglue_msa_mapping import MsaMappingError, MsaPolicy


@dataclass(frozen=True)
class ExistingItGlueMsaCatalog:
    autotask: Connector
    itglue: Connector
    actor_identity: str
    policy: MsaPolicy

    def _call(self, connector: Connector, capability: str,
              arguments: Mapping[str, Any], client_id: str | None) -> Mapping[str, Any]:
        if not self.actor_identity or self.actor_identity.startswith("jason-autonomy"):
            raise PermissionError("MSA_TRUSTED_ADMIN_READ_IDENTITY_REQUIRED")
        result = connector.execute(ConnectorRequest(
            context=ConnectorContext(
                correlation_id="itglue-msa-" + secrets.token_hex(12),
                principal_id=self.actor_identity,
                organization_id="aot", client_id=client_id,
                capability=capability, mode="observe",
            ),
            arguments=arguments,
        ))
        if result.provider != connector.provider_name or result.capability != capability:
            raise MsaMappingError("MSA_CATALOG_PROVIDER_MISMATCH")
        if not isinstance(result.data, Mapping):
            raise MsaMappingError("MSA_CATALOG_RESPONSE_INVALID")
        return result.data

    @staticmethod
    def _exact_item(payload: Mapping[str, Any]) -> Mapping[str, Any]:
        item = payload.get("item")
        if not isinstance(item, Mapping):
            raise MsaMappingError("MSA_AUTOTASK_ITEM_UNAVAILABLE")
        return item

    @staticmethod
    def _complete_items(payload: Mapping[str, Any], limit: int) -> list[Mapping[str, Any]]:
        items = payload.get("items")
        if not isinstance(items, list) or any(not isinstance(x, Mapping) for x in items):
            raise MsaMappingError("MSA_AUTOTASK_COLLECTION_INVALID")
        pg = payload.get("pageDetails")
        if not isinstance(pg, Mapping) or pg.get("nextPageUrl"):
            raise MsaMappingError("MSA_AUTOTASK_PAGINATION_INCOMPLETE")
        if len(items) >= limit:
            # Exact page saturation cannot be mistaken for complete inventory.
            raise MsaMappingError("MSA_AUTOTASK_PAGE_LIMIT_REACHED")
        return items

    @staticmethod
    def _criteria(*, company_id: int | None = None,
                  contract_category: int | None = None,
                  active_status: int | None = None,
                  limit: int) -> dict[str, str]:
        filters = []
        for key, value in (
            ("companyID", company_id),
            ("contractCategory", contract_category),
            ("status", active_status),
        ):
            if value is not None:
                filters.append({"op": "eq", "field": key, "value": value})
        return {"search": json.dumps({"filter": filters, "MaxRecords": limit},
                                     separators=(",", ":"))}

    def search_companies(self, name: str) -> list[int]:
        if not isinstance(name, str) or not 3 <= len(name.strip()) <= 100:
            raise MsaMappingError("MSA_COMPANY_SEARCH_TERM_INVALID")
        payload = self._call(
            self.autotask, "autotask.company.search",
            {"search": json.dumps({
                "filter": [{"op": "contains", "field": "companyName",
                            "value": name.strip()}],
                "MaxRecords": 25,
            }, separators=(",", ":"))},
            client_id=None,
        )
        matches = self._complete_items(payload, 25)
        ids = []
        for item in matches:
            if item.get("isActive") is True and type(item.get("id")) is int:
                ids.append(item["id"])
        return sorted(set(ids))

    def company(self, company_id: int) -> Mapping[str, Any]:
        raw = self._exact_item(self._call(
            self.autotask, "autotask.company.get", {"company_id": company_id},
            client_id=str(company_id),
        ))
        status_udfs = raw.get("userDefinedFields")
        if not isinstance(status_udfs, list):
            status_udfs = []
        status_values = [
            x.get("value") for x in status_udfs
            if isinstance(x, Mapping) and x.get("name") == "Status"
        ]
        if len(status_values) > 1:
            raise MsaMappingError("MSA_DUPLICATE_COMPANY_STATUS_UDF")
        return {
            "id": raw.get("id"), "companyName": raw.get("companyName"),
            "isActive": raw.get("isActive"), "companyType": raw.get("companyType"),
            "companyNumber": raw.get("companyNumber"),
            "creditHold": raw.get("creditHold"),
            "accountStatus": status_values[0] if status_values else None,
        }

    def contracts(self, company_id: int) -> list[Mapping[str, Any]]:
        limit = self.policy.max_contracts_per_company
        payload = self._call(
            self.autotask, "autotask.contract.search",
            self._criteria(company_id=company_id, limit=limit),
            client_id=str(company_id),
        )
        return [self._sanitized_contract(item) for item in
                self._complete_items(payload, limit)]

    @staticmethod
    def _sanitized_contract(row: Mapping[str, Any]) -> dict[str, Any]:
        return {k: row.get(k) for k in (
            "id", "companyID", "contractName", "contractCategory",
            "contractType", "status", "startDate", "endDate",
        )}

    def itglue_organization(self, org_id: int) -> Mapping[str, Any]:
        raw = self._call(self.itglue, "it_glue.organization.get",
                         {"organization_id": org_id}, client_id=None)
        data = raw.get("data")
        if not isinstance(data, Mapping) or data.get("type") != "organizations":
            raise MsaMappingError("MSA_ITGLUE_ORG_PROVIDER_RESPONSE_INVALID")
        attrs = data.get("attributes")
        if not isinstance(attrs, Mapping):
            raise MsaMappingError("MSA_ITGLUE_ORG_ATTRIBUTES_UNKNOWN")
        return {
            "id": data.get("id"),
            "attributes": {
                "name": attrs.get("name"),
                "organization-status-name": attrs.get("organization-status-name"),
                "short-name": attrs.get("short-name"),
                "psa-integration": attrs.get("psa-integration"),
                "sync-active": attrs.get("sync-active"),
            },
        }

    def search_organizations(self, name: str) -> list[dict[str, Any]]:
        if not isinstance(name, str) or not 3 <= len(name.strip()) <= 100:
            raise MsaMappingError("MSA_ORG_SEARCH_TERM_INVALID")
        raw = self._call(
            self.itglue, "it_glue.entity.query",
            {"entity": "Organizations", "filters": {"name": name.strip()},
             "page_number": 1, "page_size": 50},
            client_id=None,
        )
        meta = raw.get("meta")
        items = raw.get("data")
        if not isinstance(items, list) or len(items) >= 50:
            raise MsaMappingError("MSA_ITGLUE_ORG_SEARCH_INCOMPLETE")
        if isinstance(meta, Mapping) and meta.get("total-pages", 1) not in (None, 1):
            raise MsaMappingError("MSA_ITGLUE_ORG_SEARCH_INCOMPLETE")
        out = []
        for row in items:
            if not isinstance(row, Mapping) or row.get("type") != "organizations":
                raise MsaMappingError("MSA_ITGLUE_ORG_ITEM_INVALID")
            attrs = row.get("attributes")
            if not isinstance(attrs, Mapping):
                raise MsaMappingError("MSA_ITGLUE_ORG_ITEM_INVALID")
            if str(attrs.get("organization-status-name", "")).casefold() != "active":
                continue
            out.append({"org_id": str(row.get("id")),
                        "name": attrs.get("name"),
                        "psa_company_number": attrs.get("short-name"),
                        "psa_integrated": attrs.get("psa-integration") == "enabled"})
        return out



def build_existing_itglue_msa_catalog(
    *, openbao_url: str, transport: HttpTransport, audit: AuditSink,
    policy: MsaPolicy, reader_identity: str,
    autotask_role: Path = Path("/run/jason-secrets/openbao/autotask/role_id"),
    autotask_secret: Path = Path("/run/jason-secrets/openbao/autotask/secret_id"),
    itglue_role: Path = Path("/run/jason-secrets/openbao/it-glue/role_id"),
    itglue_secret: Path = Path("/run/jason-secrets/openbao/it-glue/secret_id"),
) -> ExistingItGlueMsaCatalog:
    """Reuse existing provider READ AppRoles; never the separate writer key."""
    if (not isinstance(reader_identity, str) or not reader_identity.strip()
            or reader_identity.startswith("jason-autonomy")
            or reader_identity == "anonymous"):
        raise PermissionError("MSA_READER_IDENTITY_REQUIRED")
    files = (autotask_role, autotask_secret, itglue_role, itglue_secret)
    if (any(path.is_symlink() or not path.is_file() for path in files)
            or len({str(path.resolve()) for path in files}) != 4):
        raise PermissionError("MSA_SEPARATE_EXISTING_READ_APPROLE_REQUIRED")
    return ExistingItGlueMsaCatalog(
        autotask=AutotaskConnector(
            secrets=OpenBaoSecretResolver(
                base_url=openbao_url,
                role_id_path=autotask_role, secret_id_path=autotask_secret,
                mappings={"autotask.readonly": DEFAULT_MAPPINGS["autotask.readonly"]},
                allowed_fields={"autotask.readonly": DEFAULT_FIELDS["autotask.readonly"]},
            ),
            transport=transport, audit=audit,
        ),
        itglue=ItGlueConnector(
            secrets=OpenBaoSecretResolver(
                base_url=openbao_url,
                role_id_path=itglue_role, secret_id_path=itglue_secret,
                mappings={"it_glue.readonly": DEFAULT_MAPPINGS["it_glue.readonly"]},
                allowed_fields={"it_glue.readonly": DEFAULT_FIELDS["it_glue.readonly"]},
            ),
            transport=transport, audit=audit,
        ),
        actor_identity=reader_identity, policy=policy,
    )
