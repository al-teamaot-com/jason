import pytest

from connectors.autotask.connector import AutotaskConnector
from connectors.autotask.retry_transport import AutotaskReadRetryTransport
from connectors.core.contracts import ConnectorTransportError


class Responses:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, **kwargs):
        self.calls.append(kwargs)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    request_bytes = request


@pytest.fixture
def waits(monkeypatch):
    delays = []
    monkeypatch.setattr('connectors.autotask.retry_transport.time.sleep', delays.append)
    monkeypatch.setattr('connectors.autotask.retry_transport.random.uniform', lambda a, b: 0)
    return delays


def test_connector_retries_a_throttled_read_once(waits):
    underlying = Responses(ConnectorTransportError('limited', status_code=429), {'ok': True})
    connector = AutotaskConnector(None, underlying, None)
    assert connector._transport.request(method='GET', url='https://example.invalid') == {'ok': True}
    assert waits == [2.0]
    assert len(underlying.calls) == 2


def test_binary_read_honors_retry_after(waits):
    underlying = Responses(ConnectorTransportError('limited', status_code=429, retry_after_seconds=4), b'data')
    assert AutotaskReadRetryTransport(underlying).request_bytes(method='GET') == b'data'
    assert waits == [4]


@pytest.mark.parametrize('method,status', [('POST', 429), ('PATCH', 429), ('GET', 500), ('GET', None)])
def test_writes_and_other_errors_are_never_retried(method, status, waits):
    underlying = Responses(ConnectorTransportError('error', status_code=status))
    with pytest.raises(ConnectorTransportError):
        AutotaskReadRetryTransport(underlying).request(method=method)
    assert len(underlying.calls) == 1
    assert waits == []


def test_prolonged_retry_after_stops_without_hammering(waits):
    underlying = Responses(ConnectorTransportError('limited', status_code=429, retry_after_seconds=60))
    with pytest.raises(ConnectorTransportError):
        AutotaskReadRetryTransport(underlying).request(method='GET')
    assert len(underlying.calls) == 1
    assert waits == []


def test_only_one_retry_and_deadline_is_respected(waits, monkeypatch):
    failure = ConnectorTransportError('limited', status_code=429)
    underlying = Responses(failure, failure)
    with pytest.raises(ConnectorTransportError):
        AutotaskReadRetryTransport(underlying).request(method='GET')
    assert len(underlying.calls) == 2
    assert waits == [2.0]
    waits.clear()
    underlying = Responses(failure)
    monkeypatch.setattr('connectors.autotask.retry_transport.bounded_transport_timeout', lambda requested: 1.0)
    with pytest.raises(ConnectorTransportError):
        AutotaskReadRetryTransport(underlying).request(method='GET')
    assert len(underlying.calls) == 1
    assert waits == []
