"""Opt-in route on an isolated Jason Starlette host. No global registration."""
from urllib.parse import parse_qsl, urlsplit

from starlette.concurrency import run_in_threadpool
from starlette.responses import PlainTextResponse

from connectors.core.http_transport import UrlLibJsonHttpTransport
from .license_reconciliation import require

CALLBACK = "/oauth/microsoft/partner/callback"


class _PartnerTransport(UrlLibJsonHttpTransport):
    follow_json_redirects = False


class PartnerCallback:
    def __init__(self, app, auth, factory, redirect):
        require(urlsplit(redirect).path == CALLBACK)
        self.auth, self.factory, self.transport = auth, factory, _PartnerTransport()
        self.redirect = redirect
        self.reader = None
        self.guard = None
        app.add_route(CALLBACK, self.handle, methods=["POST"])

    def begin(self, scopes):
        return self.auth.begin(self.redirect, scopes)

    async def handle(self, request):
        headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
        try:
            require(str(request.url) == self.redirect and
                    request.headers.get("content-type", "").split(";")[0].strip().lower()
                    == "application/x-www-form-urlencoded")
            body = bytearray()
            async for chunk in request.stream():
                require(len(body) + len(chunk) <= 16384)
                body.extend(chunk)
            fields = parse_qsl(body.decode("ascii"), keep_blank_values=True, strict_parsing=True,
                               max_num_fields=16, errors="strict")
            data = dict(fields)
            require(len(fields) == len(data) and "state" in data)
            if self.guard is not None:
                await run_in_threadpool(self.guard)
            self.reader = await run_in_threadpool(self.auth.complete, data, self.factory, self.transport)
        except Exception:
            # OAuth errors may carry sensitive details. Never echo or log them.
            return PlainTextResponse("Partner authorization unavailable", 400, headers=headers)
        return PlainTextResponse("Partner session ready", headers=headers)
