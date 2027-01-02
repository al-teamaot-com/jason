"""Source-backed requester checks; group membership never grants document access."""
from dataclasses import replace
from typing import Mapping

from connectors.core.contracts import ConnectorContext, ConnectorRequest


class ItGlueRequesterAuthorization:
    def __init__(self, connector):
        self.connector = connector

    def _context(self, request):
        return ConnectorContext(
            correlation_id=request.correlation_id, principal_id=request.principal_id,
            organization_id=request.organization_id, client_id=request.client_id,
            capability="it_glue.user.search", mode="observe",
            policy_ids=tuple(request.policy_ids), requester_kind=request.requester_kind,
        )

    def _active_user(self, context, email):
        found = self.connector.execute(ConnectorRequest(
            context=context, arguments={"email": email},
        )).data
        data = found.get("data") if isinstance(found, Mapping) else None
        meta = found.get("meta") if isinstance(found, Mapping) else None
        if (not isinstance(data, list) or len(data) != 1
                or not isinstance(meta, Mapping) or meta.get("total-count") != 1):
            return None
        entry = data[0]
        if not isinstance(entry, Mapping) or entry.get("type") != "users":
            return None
        user_id = entry.get("id")
        if not str(user_id).isdigit() or int(user_id) < 1:
            return None
        result = self.connector.execute(ConnectorRequest(
            context=replace(context, capability="it_glue.user.document_authorization.get"),
            arguments={"user_id": user_id},
        )).data
        record = result.get("data") if isinstance(result, Mapping) else None
        if (not isinstance(record, Mapping) or record.get("type") != "users"
                or str(record.get("id")) != str(user_id)):
            return None
        attrs = record.get("attributes")
        if not isinstance(attrs, Mapping):
            return None
        source_email = attrs.get("email")
        permissions = attrs.get("resource-authorizations")
        active = attrs.get("active") is True or attrs.get("status") == "active"
        if (("active" in attrs and attrs["active"] is not True)
                or ("status" in attrs and attrs["status"] != "active")):
            return None
        if not (
            isinstance(source_email, str) and source_email.strip().casefold() == email
            and attrs.get("my-glue") is False and active
            and isinstance(permissions, Mapping) and permissions.get("document") is True
        ):
            return None
        return str(user_id), attrs

    def permits_admin_document(self, *, request, email, attributes):
        if attributes.get("my-glue") is not False:
            return False
        try:
            user = self._active_user(self._context(request), email)
            return user is not None and user[1].get("role-name") == "Administrator"
        except Exception:
            return False

    def requester_in_group(self, *, request, email, group_id):
        """Test membership only; never establish or grant document authorization."""
        if isinstance(group_id, bool) or not str(group_id).isdigit() or int(group_id) < 1:
            return False
        try:
            context = self._context(request)
            user = self._active_user(context, email)
            if user is None:
                return False
            payload = self.connector.execute(ConnectorRequest(
                context=replace(context, capability="it_glue.group.membership.get"),
                arguments={"group_id": group_id},
            )).data
            group = payload.get("data") if isinstance(payload, Mapping) else None
            if (not isinstance(group, Mapping) or group.get("type") != "groups"
                    or str(group.get("id")) != str(group_id)):
                return False
            attrs = group.get("attributes")
            if not isinstance(attrs, Mapping) or attrs.get("my-glue") is not False:
                return False
            relationships = group.get("relationships")
            users = relationships.get("users") if isinstance(relationships, Mapping) else None
            members = users.get("data") if isinstance(users, Mapping) else None
            if not isinstance(members, list) or not all(isinstance(item, Mapping) for item in members):
                return False
            return any(item.get("type") == "users" and str(item.get("id")) == user[0] for item in members)
        except Exception:
            return False
