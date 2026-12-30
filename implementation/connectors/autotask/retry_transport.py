"""A single bounded retry for Autotask read requests rejected with HTTP 429."""
from __future__ import annotations

import random
import time

from connectors.core.contracts import ConnectorTransportError, bounded_transport_timeout


class AutotaskReadRetryTransport:
    """Retry a throttled GET once; never replay a mutation or an uncertain failure."""

    def __init__(self, transport):
        self._transport = transport

    def __getattr__(self, name):
        # Preserve the underlying transport's optional interfaces and diagnostics.
        return getattr(self._transport, name)

    def _request(self, operation, kwargs):
        try:
            return operation(**kwargs)
        except ConnectorTransportError as error:
            if str(kwargs.get("method", "")).upper().strip() != "GET" or error.status_code != 429:
                raise
            retry_after = error.retry_after_seconds
            if retry_after is not None and retry_after > 10:
                raise
            delay = max(2.0, retry_after or 0.0) + random.uniform(0, 0.5)
            # Do not wait beyond the governed execution deadline or start a
            # provider request with no time remaining to receive its response.
            if bounded_transport_timeout(delay + 1.0) < delay + 1.0:
                raise
            time.sleep(delay)
            return operation(**kwargs)

    def request(self, **kwargs):
        return self._request(self._transport.request, kwargs)

    def request_bytes(self, **kwargs):
        return self._request(self._transport.request_bytes, kwargs)
