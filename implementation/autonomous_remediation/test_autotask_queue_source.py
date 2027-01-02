from .autotask_queue_source import AutotaskQueueDiscoveryConfig, AutotaskQueueSource


class Reads:
    def __init__(self):
        self.calls = []

    def execute(self, capability, arguments):
        self.calls.append((capability, dict(arguments)))
        if capability == "service.entity.fields.describe":
            return {
                "status": "succeeded",
                "evidence": {"data": {"fields": [
                    {"name": "queueID", "picklistValues": [
                        {"value": "100", "label": "Jason", "isActive": True},
                        {"value": "200", "label": "Help Desk I", "isActive": True},
                    ]},
                    {"name": "priority", "picklistValues": [
                        {"value": "4", "label": "Critical", "sortOrder": 1, "isActive": True},
                        {"value": "1", "label": "High", "sortOrder": 2, "isActive": True},
                        {"value": "2", "label": "Medium", "sortOrder": 3, "isActive": True},
                    ]},
                    {"name": "status", "picklistValues": [
                        {"value": "1", "label": "New", "isActive": True},
                        {"value": "8", "label": "In Progress", "isActive": True},
                        {"value": "42", "label": "Waiting Device Access", "isActive": True},
                        {"value": "99", "label": "Complete", "isActive": True},
                    ]},
                    {"name": "source", "picklistValues": [
                        {"value": "-2", "label": "Insourced", "isActive": True},
                        {"value": "2", "label": "Phone", "isActive": True},
                        {"value": "13", "label": "Recurring", "isActive": True},
                    ]},
                ]}},
            }
        queue = arguments["filters"]["queueID"]
        status = arguments["status"]
        items = []
        if queue == 100 and status == "In Progress":
            items = [
                {"id": 10, "priority": 2, "queueID": 100, "status": 8, "source": 2, "assignedResourceID": 99,
                 "lastTrackedModificationDateTime": "2026-09-25T10:00:00Z", "title": "owned"},
                {"id": 11, "priority": 4, "queueID": 100, "status": 8, "source": 2, "assignedResourceID": None,
                 "lastTrackedModificationDateTime": "2026-09-25T10:01:00Z", "title": "critical"},
            ]
        if queue == 100 and status == "Waiting Device Access":
            items = [
                {"id": 12, "priority": 2, "queueID": 100, "status": 42, "source": 2, "assignedResourceID": None,
                 "lastTrackedModificationDateTime": "2026-09-25T10:05:00Z", "title": "waiting device"},
            ]
        if queue == 200 and status == "New":
            items = [
                {"id": 20, "priority": 1, "queueID": 200, "status": 1, "source": 2, "assignedResourceID": None,
                 "lastTrackedModificationDateTime": "2026-09-25T10:02:00Z", "title": "unassigned"},
                {"id": 21, "priority": 4, "queueID": 200, "status": 1, "source": 2, "assignedResourceID": 123,
                 "lastTrackedModificationDateTime": "2026-09-25T10:03:00Z", "title": "human-owned"},
            ]
        return {"status": "succeeded", "evidence": {"data": {"items": items}}}


def config(**overrides):
    values = dict(
        owned_queue_labels=("Jason",),
        discovery_queue_labels=("Help Desk I",),
        owned_status_labels=("In Progress",),
        discovery_status_labels=("New",),
        page_size=100,
        allow_assigned_discovery=False,
    )
    values.update(overrides)
    return AutotaskQueueDiscoveryConfig(**values)


def test_live_metadata_drives_queue_ids_and_priority_order():
    reads = Reads()
    source = AutotaskQueueSource(reads=reads, config=config())
    found = source.reconcile_candidates()
    by_id = {item.resource_id: item for item in found}
    assert set(by_id) == {"10", "11", "20"}
    assert by_id["11"].priority > by_id["20"].priority > by_id["10"].priority
    assert by_id["11"].source_queue == "Jason"
    assert by_id["20"].source_queue == "Help Desk I"


def test_status_label_resolution_uses_verified_active_metadata_and_rejects_unknown():
    reads = Reads()
    source = AutotaskQueueSource(reads=reads, config=config())
    assert source.resolve_status_label(8) == "In Progress"
    assert source.resolve_status_label("99") == "Complete"
    assert source.resolve_status_label(999) is None
    assert source.resolve_status_label(True) is None
    assert source.resolve_status_label(-1) is None
    assert [cap for cap, _ in reads.calls].count("service.entity.fields.describe") == 1


def test_signed_ticket_sources_do_not_abort_discovery_or_bypass_exclusions():
    class SignedSourceReads(Reads):
        def execute(self, capability, arguments):
            result = super().execute(capability, arguments)
            if capability == "service.ticket.search" and arguments["filters"]["queueID"] == 200 and arguments["status"] == "New":
                result["evidence"]["data"]["items"].extend([
                    {"id": 22, "priority": 1, "queueID": 200, "status": 1, "source": -2, "assignedResourceID": None},
                    {"id": 23, "priority": 1, "queueID": 200, "status": 1, "source": "-1", "assignedResourceID": None},
                    {"id": 24, "priority": 1, "queueID": 200, "status": 1, "source": 13, "assignedResourceID": None},
                    {"id": 25, "priority": 1, "queueID": 200, "status": 1, "source": -2, "assignedResourceID": 123},
                ])
            return result

    source = AutotaskQueueSource(reads=SignedSourceReads(), config=config())
    candidates = {item.resource_id for item in source.reconcile_candidates()}
    assert candidates == {"10", "11", "20", "22", "23"}
    assert source.last_trace.excluded_ticket_source == 1


def test_non_jason_assigned_ticket_is_not_stolen_by_default():
    source = AutotaskQueueSource(reads=Reads(), config=config())
    found = source.reconcile_candidates()
    assert "21" not in {item.resource_id for item in found}


def test_owned_jason_ticket_remains_eligible_even_if_assigned():
    source = AutotaskQueueSource(reads=Reads(), config=config())
    found = {item.resource_id: item for item in source.reconcile_candidates()}
    assert found["10"].owned_by_jason is True


def test_source_version_uses_autotask_modification_marker():
    source = AutotaskQueueSource(reads=Reads(), config=config())
    found = {item.resource_id: item for item in source.reconcile_candidates()}
    assert found["20"].source_version == "2026-09-25T10:02:00Z"


def test_missing_queue_label_fails_closed():
    source = AutotaskQueueSource(
        reads=Reads(),
        config=config(discovery_queue_labels=("Missing Queue",)),
    )
    try:
        source.reconcile_candidates()
    except ValueError as exc:
        assert "Missing Queue" in str(exc)
    else:
        raise AssertionError("missing queue should fail closed")


def test_configured_jason_resource_assignment_is_eligible_outside_jason_queue():
    class JasonAssignedReads(Reads):
        def execute(self, capability, arguments):
            result = super().execute(capability, arguments)
            if capability == "service.ticket.search" and arguments["filters"]["queueID"] == 200 and arguments["status"] == "New":
                result = {"status": "succeeded", "evidence": {"data": {"items": [
                    {"id": 22, "priority": 4, "queueID": 200, "status": 1, "source": 2, "assignedResourceID": 999,
                     "lastTrackedModificationDateTime": "2026-09-25T10:04:00Z", "title": "jason assigned"},
                ]}}}
            return result

    source = AutotaskQueueSource(
        reads=JasonAssignedReads(),
        config=config(owned_resource_ids=(999,)),
    )
    found = {item.resource_id: item for item in source.reconcile_candidates()}
    assert "22" in found
    assert found["22"].owned_by_jason is True
    assert found["22"].urgent is True


def test_waiting_device_access_is_reconciled_as_owned_jason_work():
    source = AutotaskQueueSource(
        reads=Reads(),
        config=config(owned_status_labels=("In Progress", "Waiting Device Access")),
    )
    found = {item.resource_id: item for item in source.reconcile_candidates()}
    assert "12" in found
    assert found["12"].owned_by_jason is True
    assert found["12"].context["_jason_source_status_label"] == "Waiting Device Access"


def test_queue_discovery_paginates_until_short_page():
    class PagedReads(Reads):
        def execute(self, capability, arguments):
            if capability == "service.entity.fields.describe":
                return super().execute(capability, arguments)
            self.calls.append((capability, dict(arguments)))
            if arguments["filters"]["queueID"] != 200 or arguments["status"] != "New":
                return {"status": "succeeded", "evidence": {"data": {"items": []}}}
            after = arguments.get("after_resource_id")
            if after is None:
                items = [
                    {"id": 20, "priority": 1, "queueID": 200, "status": 1, "source": 2, "assignedResourceID": None, "title": "page 1 a"},
                    {"id": 21, "priority": 2, "queueID": 200, "status": 1, "source": 2, "assignedResourceID": None, "title": "page 1 b"},
                ]
            elif after == 21:
                items = [
                    {"id": 22, "priority": 1, "queueID": 200, "status": 1, "source": 2, "assignedResourceID": None, "title": "page 2"},
                ]
            else:
                raise AssertionError(f"unexpected cursor: {after}")
            return {"status": "succeeded", "evidence": {"data": {"items": items}}}

    reads = PagedReads()
    source = AutotaskQueueSource(reads=reads, config=config(owned_queue_labels=(), page_size=2))
    found = {item.resource_id for item in source.reconcile_candidates()}
    assert found == {"20", "21", "22"}
    ticket_calls = [args for capability, args in reads.calls if capability == "service.ticket.search"]
    assert [call.get("after_resource_id") for call in ticket_calls] == [None, 21]


def test_open_scope_search_traverses_all_pages_and_retains_assigned_for_assessment():
    class OpenReads(Reads):
        def execute(self, capability, arguments):
            if capability == "service.entity.fields.describe":
                return super().execute(capability, arguments)
            self.calls.append((capability, dict(arguments)))
            assert arguments["status"] == "open"
            after = arguments.get("after_resource_id")
            if after is None:
                items = [
                    {"id": 30, "priority": 1, "queueID": 200, "status": 1,
                     "assignedResourceID": None, "title": "page1-a"},
                    {"id": 31, "priority": 2, "queueID": 200, "status": 8,
                     "assignedResourceID": 123, "title": "page1-human"},
                ]
            elif after == 31:
                items = [
                    {"id": 32, "priority": 4, "queueID": 200, "status": 42,
                     "assignedResourceID": None, "title": "page2"},
                ]
            else:
                raise AssertionError(after)
            return {"status": "succeeded", "evidence": {"data": {"items": items}}}

    reads = OpenReads()
    source = AutotaskQueueSource(
        reads=reads,
        config=config(
            owned_queue_labels=(),
            page_size=2,
            use_open_status_search=True,
            assessment_include_assigned=True,
        ),
    )
    found = {item.resource_id: item for item in source.reconcile_candidates()}
    assert set(found) == {"30", "31", "32"}
    assert found["31"].context["_jason_assigned_elsewhere"] is True
    assert found["32"].context["_jason_source_status_label"] == "Waiting Device Access"
    assert source.last_trace.pages_traversed == 2
    assert source.last_trace.provider_items == 3
    assert source.last_trace.unique_candidates == 3
    assert source.last_trace.assigned_elsewhere == 1


def test_ticket_search_retries_one_transient_failure():
    class FlakyReads(Reads):
        def __init__(self):
            super().__init__()
            self.failed = False

        def execute(self, capability, arguments):
            if capability == "service.ticket.search" and not self.failed:
                self.failed = True
                self.calls.append((capability, dict(arguments)))
                raise RuntimeError("CAPABILITY_INVOCATION_FAILED")
            return super().execute(capability, arguments)

    reads = FlakyReads()
    source = AutotaskQueueSource(reads=reads, config=config())
    found = {item.resource_id for item in source.reconcile_candidates()}
    assert {"10", "11", "20"}.issubset(found)
    ticket_calls = [args for capability, args in reads.calls if capability == "service.ticket.search"]
    assert len(ticket_calls) >= 3


def test_ticket_search_fails_after_two_attempts():
    class BrokenReads(Reads):
        def execute(self, capability, arguments):
            if capability == "service.ticket.search":
                self.calls.append((capability, dict(arguments)))
                raise RuntimeError("CAPABILITY_INVOCATION_FAILED")
            return super().execute(capability, arguments)

    reads = BrokenReads()
    source = AutotaskQueueSource(reads=reads, config=config())
    try:
        source.reconcile_candidates()
    except RuntimeError as exc:
        assert "CAPABILITY_INVOCATION_FAILED" in str(exc)
    else:
        raise AssertionError("persistent search failure must still fail closed")
    ticket_calls = [args for capability, args in reads.calls if capability == "service.ticket.search"]
    assert len(ticket_calls) == 2


def test_recurring_source_is_excluded_from_jason_admission():
    class RecurringReads(Reads):
        def execute(self, capability, arguments):
            result = super().execute(capability, arguments)
            if capability == "service.ticket.search" and arguments["filters"]["queueID"] == 200 and arguments["status"] == "New":
                return {"status": "succeeded", "evidence": {"data": {"items": [
                    {"id": 40, "priority": 1, "queueID": 200, "status": 1, "source": 13, "assignedResourceID": None,
                     "lastTrackedModificationDateTime": "2026-10-03T12:00:00Z", "title": "recurring maintenance"},
                    {"id": 41, "priority": 1, "queueID": 200, "status": 1, "source": 2, "assignedResourceID": None,
                     "lastTrackedModificationDateTime": "2026-10-03T12:01:00Z", "title": "phone ticket"},
                ]}}}
            return result

    source = AutotaskQueueSource(reads=RecurringReads(), config=config(owned_queue_labels=()))
    found = {item.resource_id for item in source.reconcile_candidates()}
    assert "40" not in found
    assert "41" in found
    assert source.last_trace.excluded_ticket_source == 1
