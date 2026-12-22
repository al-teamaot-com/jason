"""In-process, one-session pilot. Only the Microsoft form POST is web-facing."""
from threading import Lock
from urllib.parse import urlsplit

from connectors.microsoft_graph.group_reader import canonical_uuid
from connectors.microsoft_graph.token import MicrosoftCertificateCredential, MICROSOFT_AUTHORITY_HOST
from orchestrator.gdap_onboarding import DIRECTORY_READERS, onboard
from orchestrator.license_reconciliation import require
from orchestrator.partner_authorization import PartnerAuthorization, PARTNER
from orchestrator.partner_callback import CALLBACK, PartnerCallback


def _factory(credential):
    from msal import ConfidentialClientApplication

    require(isinstance(credential, MicrosoftCertificateCredential))

    def create(*, client_id, authority, token_cache):
        return ConfidentialClientApplication(
            client_id=client_id, authority=authority, token_cache=token_cache,
            client_credential={"private_key": credential.private_key_pem,
                               "thumbprint": credential.certificate_thumbprint,
                               "public_certificate": credential.certificate_pem})
    return create


class HostedPilot:
    """Trusted host settings only. The approved client/tenant pairs must come
    independently from the reviewed pilot scope, never from HTTP parameters.
    """

    def __init__(self, app, *, home, redirect, application_id, user_id, credential,
                 approved, bindings, scopes):
        from msal import TokenCache

        require(app.middleware_stack is None and not any(
            getattr(r, "path", None) == CALLBACK for r in app.routes))
        require(scopes == PARTNER and urlsplit(redirect).scheme == "https")
        bindings = tuple(bindings)
        require(len(approved) == len(bindings) == 2 and
                {b.scope.client: b.scope.tenant for b in bindings} == dict(approved))
        for b in bindings:
            require(b.reader_role_id == DIRECTORY_READERS and canonical_uuid(b.group_id)
                    and b.domain == b.domain.strip().lower() and "." in b.domain)
        home, application_id = canonical_uuid(home), canonical_uuid(application_id)
        factory = _factory(credential)
        partner = factory(client_id=application_id, authority=MICROSOFT_AUTHORITY_HOST + "/" + home,
                          token_cache=TokenCache())
        auth = PartnerAuthorization(partner, user_id, home, application_id, bindings)
        self._lock = Lock()
        self._approved = dict(approved)
        self._route = PartnerCallback(app, auth, factory, redirect)
        self._app = app
        self._registered = app.routes[-1]

    def set_guard(self, check):
        self._route.guard = check

    def begin(self):
        with self._lock:
            require(self._route is not None)
            return self._route.begin(PARTNER)

    def validate(self, client, *, include_users=False):
        with self._lock:
            route = self._route
            if not route or not route.reader or client not in self._approved:
                raise PermissionError("No active authorized pilot for this client")
            require(route.auth.bindings[client].scope.tenant == self._approved[client])
            return onboard(route.auth, client, include_users=include_users)

    def close(self):
        """Remove this route and release references to the private in-memory cache."""
        with self._lock:
            if self._route is not None:
                self._app.routes.remove(self._registered)
                self._registered = self._route = None
