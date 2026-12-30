"""Conservative source-backed IT Glue administrator document check.

A provider user record without a positive active state is insufficient. IT Glue
MyGlue assets and ordinary user/group permissions require separate evidence.
"""
from dataclasses import replace
from typing import Mapping

from connectors.core.contracts import ConnectorContext, ConnectorRequest


class ItGlueRequesterAuthorization:
    def __init__(self, connector):
        self.connector = connector

    def permits_admin_document(self, *, request, email, attributes):
        if attributes.get("my-glue") is not False:
            return False
        base = ConnectorContext(
            correlation_id=request.correlation_id, principal_id=request.principal_id,
            organization_id=request.organization_id, client_id=request.client_id,
            capability="it_glue.user.search", mode="observe",
            policy_ids=tuple(request.policy_ids), requester_kind=request.requester_kind,
        )
        try:
            found = self.connector.execute(ConnectorRequest(
                context=base, arguments={"email": email},
            )).data
            data = found.get("data") if isinstance(found, Mapping) else None
            meta = found.get("meta") if isinstance(found, Mapping) else None
            if (not isinstance(data, list) or len(data) != 1
                    or not isinstance(meta, Mapping) or meta.get("total-count") != 1):
                return False
            entry = data[0]
            if not isinstance(entry, Mapping) or entry.get("type") != "users":
                return False
            user_id = entry.get("id")
            if not str(user_id).isdigit() or int(user_id) < 1:
                return False
            result = self.connector.execute(ConnectorRequest(
                context=replace(base, capability="it_glue.user.document_authorization.get"),
                arguments={"user_id": user_id},
            )).data
            record = result.get("data") if isinstance(result, Mapping) else None
            if not isinstance(record, Mapping) or record.get("type") != "users" or str(record.get("id")) != str(user_id):
                return False
            a = record.get("attributes")
            if not isinstance(a, Mapping):
                return False
            source_email = a.get("email")
            permissions = a.get("resource-authorizations")
            active = a.get("active") is True or a.get("status") == "active"
            if (("active" in a and a["active"] is not True)
                    or ("status" in a and a["status"] != "active")):
                return False
            return bool(
                isinstance(source_email, str) and source_email.strip().casefold() == email
                and a.get("role-name") == "Administrator"
                and a.get("my-glue") is False
                and active
                and isinstance(permissions, Mapping) and permissions.get("document") is True
            )
        except Exception:
            return False
