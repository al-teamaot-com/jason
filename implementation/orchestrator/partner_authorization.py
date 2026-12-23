"""Isolated AOT session and GDAP authorization for the existing licensing reader.

The trusted host supplies a fresh, dedicated in-memory MSAL client, approved
bindings and a no-redirect Graph transport. No grant operation or persistent cache.
Only the server retains the single-use MSAL flow and the resulting reader.
"""
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from threading import Lock
from hmac import compare_digest
import re

from connectors.microsoft_graph.group_reader import canonical_uuid
from .license_reconciliation import Scope, identifier, require
from .partner_licensing import PartnerAccess, PartnerLicensing, PROFILE, _utc

PARTNER = frozenset({"User.Read", "DelegatedAdminRelationship.Read.All"})
GRAPH = "https://graph.microsoft.com/v1.0/"


@dataclass(frozen=True)
class Binding:
    scope: Scope
    domain: str
    relationship_id: str | None
    group_id: str
    reader_role_id: str


def _roles(row):
    return {canonical_uuid(r["roleDefinitionId"]) for r in row["accessDetails"]["unifiedRoles"]}


class PartnerAuthorization:
    def __init__(self, partner, user, home, app, bindings, *, clock=_utc):
        self.home, self.app = canonical_uuid(home), canonical_uuid(app)
        self.user = canonical_uuid(user)
        self.account = self.user + "." + self.home
        self.partner, self.clock = partner, clock
        self._lock = Lock()
        self.bindings = {}
        self.pending = None
        self.ready = False
        require(partner.authority.tenant == self.home and partner.client_id == self.app
                and partner.authority.instance == "login.microsoftonline.com")
        tenants, domains, relationships = {self.home}, set(), set()
        for b in bindings:
            tenant = canonical_uuid(b.scope.tenant)
            client = identifier(b.scope.client)
            domain = identifier(b.domain).lower()
            rid = b.relationship_id
            require(client not in self.bindings and tenant not in tenants and domain not in domains)
            if rid is not None:
                require(re.fullmatch(r"[A-Za-z0-9_-]+", identifier(rid)) and rid not in relationships)
            self.bindings[client] = b
            tenants.add(tenant)
            domains.add(domain)
            relationships.add(rid)

    def begin(self, registered_redirect, delegated_scopes):
        """Server configuration only. Silent partner SSO, never prompt for consent."""
        if delegated_scopes != PARTNER:
            raise PermissionError("Missing or unexpected partner delegated permissions")
        uri = urlsplit(identifier(registered_redirect))
        require(not self.ready and self.pending is None and uri.scheme == "https"
                and uri.hostname and uri.username is None and not uri.fragment and not uri.query)
        flow = self.partner.initiate_auth_code_flow(
            scopes=["https://graph.microsoft.com/" + s for s in sorted(PARTNER)],
            redirect_uri=registered_redirect, prompt="none", response_mode="form_post")
        self.pending = flow, self.clock()
        return flow["auth_uri"]

    def complete(self, response, factory, transport):
        with self._lock:
            require(self.pending is not None and isinstance(response.get("state"), str)
                    and compare_digest(self.pending[0]["state"], response["state"]))
            pending, self.pending = self.pending, None
        require(pending is not None and timedelta(0) <= self.clock() - pending[1] < timedelta(minutes=5))
        require("error" not in response and bool(response.get("code")))
        result = self.partner.acquire_token_by_auth_code_flow(pending[0], response)
        claims = result.get("id_token_claims") or {}
        scopes = {s.removeprefix("https://graph.microsoft.com/") for s in result.get("scope", "").split()}
        if ("error" in result or claims.get("tid") != self.home or claims.get("oid") != self.user
                or claims.get("aud") != self.app or not isinstance(claims.get("amr"), list)
                or "mfa" not in claims["amr"]
                or scopes - {"openid", "profile", "email", "offline_access"} != PARTNER
                or not result.get("access_token")):
            raise PermissionError("Partner MFA session unavailable")
        require(result.get("token_type", "").lower() == "bearer"
                and type(result.get("expires_in")) is int and result["expires_in"] > 0)
        self._bearer = identifier(result["access_token"])
        self._until = pending[1] + timedelta(seconds=result["expires_in"])
        self._transport = transport
        self._factory = factory
        self.ready = True
        return self._reader()

    def _reader(self, binding=None):
        def resolve(client):
            return self._access(client, binding)
        return PartnerLicensing(self.partner, self.account, self._factory, resolve, self._transport,
                                clock=self.clock)

    def _get(self, url, params=None):
        if self.clock() >= self._until:
            raise PermissionError("Partner session expired")
        data = self._transport.request(method="GET", url=url, params=params,
                                       headers={"Authorization": "Bearer " + self._bearer},
                                       timeout_seconds=20.0)
        require(isinstance(data, dict) and "error" not in data)
        return data

    def _rows(self, path, params=None):
        url, seen = path, set()
        for _ in range(100):
            page = self._get(url, params)
            require(isinstance(page["value"], list))
            yield from page["value"]
            if "@odata.nextLink" not in page:
                return
            url, params = identifier(page["@odata.nextLink"]), None
            require(url.startswith(path + "?") and len(url) <= 4096 and url not in seen)
            seen.add(url)
        raise ValueError("Partner page limit")

    def _member(self, group):
        groups = self._rows(GRAPH + "me/memberOf", {"$select": "id"})
        return any(g.get("@odata.type") == "#microsoft.graph.group"
                   and g["id"] == canonical_uuid(group) for g in groups)

    def _access(self, client, binding=None):
        b = self.bindings.get(client)
        if not self.ready or b is None:
            return None
        if binding is not None:
            require(binding.relationship_id and re.fullmatch(r"[A-Za-z0-9_-]+", binding.relationship_id)
                    and replace(binding, relationship_id=b.relationship_id) == b
                    and b.relationship_id in (None, binding.relationship_id))
            b = binding
        if not b.relationship_id or not self._member(b.group_id):
            return None
        now = self.clock()
        path = GRAPH + "tenantRelationships/delegatedAdminRelationships/" + b.relationship_id
        r = self._get(path)
        if not ("error" not in r and r["id"] == b.relationship_id and r["customer"]["tenantId"] == b.scope.tenant
                and r["status"] == "active" and canonical_uuid(b.reader_role_id) in _roles(r)):
            return None
        expiry = datetime.fromisoformat(r["endDateTime"].replace("Z", "+00:00"))
        if expiry.tzinfo is None or expiry <= now:
            return None
        for row in self._rows(path + "/accessAssignments"):
            container = row["accessContainer"]
            if (row["status"] == "active" and container["accessContainerType"] == "securityGroup"
                    and container["accessContainerId"] == b.group_id and b.reader_role_id in _roles(row)):
                return PartnerAccess(b.scope, b.domain, self.home, self.account, self.app,
                                     "active", expiry.astimezone(timezone.utc), True, frozenset(PROFILE.application_permissions))
        return None
