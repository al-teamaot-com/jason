import pytest

from connectors.core.provider_adaptation import (
    BoundedCollectionReadAdapter,
    ProviderEvidenceInconsistentError,
)


def test_consistent_nonempty_collection_requires_no_probe():
    calls = []

    adapter = BoundedCollectionReadAdapter()

    result = adapter.recover(
        payload={
            "pageDetails": {"count": 2, "totalCount": 2},
            "sites": [{"name": "A"}, {"name": "B"}],
        },
        collection_key="sites",
        request_arguments={},
        probe=lambda args: calls.append(args),
    )

    assert len(result.payload["sites"]) == 2
    assert result.observation is None
    assert calls == []


def test_empty_collection_with_declared_records_recovers_from_bounded_probe():
    calls = []

    def probe(arguments):
        calls.append(dict(arguments))
        if arguments["page"] == 0 and arguments["max"] == 25:
            return {
                "pageDetails": {
                    "count": 25,
                    "totalCount": 46,
                },
                "sites": [{"name": f"Site {n}"} for n in range(25)],
            }
        return {
            "pageDetails": {
                "count": 0,
                "totalCount": 46,
            },
            "sites": [],
        }

    adapter = BoundedCollectionReadAdapter(max_probes=5)

    result = adapter.recover(
        payload={
            "pageDetails": {
                "count": 0,
                "totalCount": 46,
                "prevPageUrl": (
                    "https://provider.example/sites?max=250&page=0"
                ),
            },
            "sites": [],
        },
        collection_key="sites",
        request_arguments={"page": 1, "max": 250},
        probe=probe,
    )

    assert len(result.payload["sites"]) == 25
    assert result.observation is not None
    assert result.observation.recovered is True
    assert result.observation.accepted_arguments == {
        "page": 0,
        "max": 25,
    }
    assert calls


def test_inconsistent_collection_fails_closed_after_probe_budget():
    adapter = BoundedCollectionReadAdapter(max_probes=3)

    with pytest.raises(
        ProviderEvidenceInconsistentError,
        match="reported 46 sites",
    ):
        adapter.recover(
            payload={
                "pageDetails": {
                    "count": 0,
                    "totalCount": 46,
                    "prevPageUrl": (
                        "https://provider.example/sites?max=250&page=0"
                    ),
                },
                "sites": [],
            },
            collection_key="sites",
            request_arguments={"page": 1, "max": 250},
            probe=lambda arguments: {
                "pageDetails": {
                    "count": 0,
                    "totalCount": 46,
                },
                "sites": [],
            },
        )


def test_zero_total_empty_collection_is_valid_empty_evidence():
    calls = []

    adapter = BoundedCollectionReadAdapter()

    result = adapter.recover(
        payload={
            "pageDetails": {
                "count": 0,
                "totalCount": 0,
            },
            "sites": [],
        },
        collection_key="sites",
        request_arguments={},
        probe=lambda args: calls.append(args),
    )

    assert result.payload["sites"] == []
    assert result.observation is None
    assert calls == []


def test_complete_collection_aggregates_provider_pages():
    calls = []

    first = {
        "pageDetails": {
            "count": 25,
            "totalCount": 46,
            "nextPageUrl": "https://provider.example/sites?max=25&page=1",
        },
        "sites": [{"name": f"Site {n}"} for n in range(1, 26)],
    }

    def probe(arguments):
        calls.append(dict(arguments))
        assert arguments == {"page": 1, "max": 25}
        return {
            "pageDetails": {
                "count": 21,
                "totalCount": 46,
                "nextPageUrl": None,
            },
            "sites": [
                {"name": f"Site {n}"}
                for n in range(26, 47)
            ],
        }

    adapter = BoundedCollectionReadAdapter()

    result = adapter.recover(
        payload=first,
        collection_key="sites",
        request_arguments={
            "result_intent": "enumerate",
            "completeness_requirement": "complete",
        },
        probe=probe,
        complete=True,
    )

    assert len(result.payload["sites"]) == 46
    assert result.payload["pageDetails"]["count"] == 46
    assert result.observation is not None
    assert result.observation.complete is True
    assert result.observation.pages_aggregated == 2
    assert result.observation.final_count == 46
    assert calls == [{"page": 1, "max": 25}]


@pytest.mark.parametrize("total", [None, "invalid", -1, 0.5, True])
def test_missing_or_invalid_total_does_not_prove_complete(total):
    result = BoundedCollectionReadAdapter().recover(
        payload={"pageDetails": {"totalCount": total}, "sites": []},
        collection_key="sites", request_arguments={}, probe=lambda _: {}, complete=True,
    )
    assert result.observation is None or result.observation.complete is not True


def test_complete_empty_collection_requires_consistent_zero_total():
    result = BoundedCollectionReadAdapter().recover(
        payload={"pageDetails": {"totalCount": 0}, "sites": []},
        collection_key="sites", request_arguments={}, probe=lambda _: {}, complete=True,
    )
    assert result.observation.complete is True


@pytest.mark.parametrize("details, sites", [
    ({"totalCount": 0}, [{"name": "unexpected"}]),
    ({"totalCount": 0, "nextPageUrl": "https://provider.example/sites?page=1"}, []),
    ({"totalCount": 1, "nextPageUrl": "https://provider.example/sites?page=1"}, [{"name": "one"}]),
])
def test_contradictory_total_or_continuation_is_not_complete(details, sites):
    with pytest.raises(ProviderEvidenceInconsistentError):
        BoundedCollectionReadAdapter().recover(
            payload={"pageDetails": details, "sites": sites}, collection_key="sites",
            request_arguments={}, probe=lambda _: {}, complete=True,
        )


@pytest.mark.parametrize("total", [None, 3, "bad"])
def test_changed_or_missing_total_on_later_page_is_not_complete(total):
    first = {"sites": [{"name": "one"}], "pageDetails": {
        "count": 1, "totalCount": 2, "nextPageUrl": "https://provider.example/sites?max=1&page=1"
    }}
    later = {"sites": [{"name": "two"}], "pageDetails": {
        "count": 1, "totalCount": total, "nextPageUrl": None
    }}
    with pytest.raises(ProviderEvidenceInconsistentError, match="total changed or is missing"):
        BoundedCollectionReadAdapter().recover(
            payload=first, collection_key="sites", request_arguments={}, probe=lambda _: later, complete=True
        )


@pytest.mark.parametrize("total, items", [(0, []), (None, []), (1, [{"name": "one"}])])
def test_recovery_cannot_turn_changed_total_into_complete_coverage(total, items):
    initial = {"sites": [], "pageDetails": {"totalCount": 2, "count": 0,
        "prevPageUrl": "https://provider.example/sites?max=2&page=0"}}
    recovered = {"sites": items, "pageDetails": {"totalCount": total, "count": len(items)}}
    with pytest.raises(ProviderEvidenceInconsistentError):
        BoundedCollectionReadAdapter(max_probes=1).recover(
            payload=initial, collection_key="sites", request_arguments={},
            probe=lambda _: recovered, complete=True,
        )


@pytest.mark.parametrize("first_count", [0, 1, 3])
def test_complete_read_rejects_declared_total_over_item_limit_before_probing(first_count):
    calls = []
    first = {"items": [{"id": n} for n in range(first_count)], "pageDetails": {
        "totalCount": 3, "nextPageUrl": "https://provider.example/items?max=2&page=1"
    }}
    with pytest.raises(ProviderEvidenceInconsistentError, match="exceeds bounded limit"):
        BoundedCollectionReadAdapter(max_items=2).recover(
            payload=first, collection_key="items", request_arguments={},
            probe=lambda args: calls.append(args), complete=True,
        )
    assert calls == []


def test_complete_read_accepts_exact_item_limit():
    payload = {"items": [{"id": 1}, {"id": 2}],
               "pageDetails": {"totalCount": 2, "nextPageUrl": None}}
    result = BoundedCollectionReadAdapter(max_items=2).recover(
        payload=payload, collection_key="items", request_arguments={},
        probe=lambda _: None, complete=True,
    )
    assert result.observation.complete is True
    assert len(result.payload["items"]) == 2


@pytest.mark.parametrize("page, count", [(0, 0), (0, True), (1, 3), (1, "bad")])
def test_complete_read_rejects_inconsistent_page_count(page, count):
    pages = [
        {"items": [{"id": 1}], "pageDetails": {
            "totalCount": 2, "count": 1, "nextPageUrl": "https://provider.example/items?max=1&page=1",
        }},
        {"items": [{"id": 2}], "pageDetails": {"totalCount": 2, "count": 1}},
    ]
    pages[page]["pageDetails"]["count"] = count
    with pytest.raises(ProviderEvidenceInconsistentError, match="page count"):
        BoundedCollectionReadAdapter().recover(
            payload=pages[0], collection_key="items", request_arguments={},
            probe=lambda _: pages[1], complete=True,
        )
