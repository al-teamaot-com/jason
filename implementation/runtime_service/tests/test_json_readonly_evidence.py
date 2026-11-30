"""Shared inert evidence-shape checks: no authenticity or action inference."""
import pytest

from jason_runtime.json_readonly_evidence import bounded_record_shape


@pytest.mark.parametrize("rows", [
    None, "[]", b"[]", {"key": "value"}, ["missing map"],
    [1], [None], [[], {}],
])
def test_reject_non_record_collections(rows):
    assert not bounded_record_shape(rows, maximum=100)


def test_accept_empty_or_bounded_mapping_records_only_when_allowed():
    assert bounded_record_shape([], maximum=2)
    assert not bounded_record_shape([], maximum=2, nonempty=True)
    assert bounded_record_shape([{"a": 1}], maximum=2, nonempty=True)
    assert bounded_record_shape(({"a": 1}, {"a": 2}), maximum=2)
    assert not bounded_record_shape([{}, {}, {}], maximum=2)
    assert not bounded_record_shape([{}], maximum=True)
    assert not bounded_record_shape([{}], maximum=0)
