from __future__ import annotations

from datetime import datetime, timezone

import pytest

from kernel.capabilities import CapabilityRegistryService, InMemoryCapabilityRegistry
from kernel.execution_providers import (
    ExecutionProviderRegistryService,
    InMemoryExecutionProviderRegistry,
)
from orchestrator.conversation_resource_intent import (
    GovernedResourceConversationIntentResolver,
    MetadataFirstResourceInquiryInterpreter,
    ReasonedResourceInquiryInterpreter,
)
from orchestrator.resource_capability_catalog import register_endpoint_resource_foundation
from orchestrator.resource_inquiry import GovernedResourceInquiryPlanner
from orchestrator.resource_reasoner import MetadataResourceCapabilityReasoner
from orchestrator.teams_conversation_flow import BoundConversationPrincipal


NOW = datetime(2026, 8, 10, tzinfo=timezone.utc)


class Reasoner:
    def __init__(self, proposal):
        self.proposal = proposal
        self.calls = []

    def propose(self, *, text, organization_id, client_id):
        self.calls.append(
            {
                "text": text,
                "organization_id": organization_id,
                "client_id": client_id,
            }
        )
        return self.proposal


def principal():
    return BoundConversationPrincipal(
        principal_id="person-al",
        organization_id="aot",
        client_id=None,
    )


def resolver(proposal):
    capabilities = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    providers = ExecutionProviderRegistryService(registry=InMemoryExecutionProviderRegistry())
    register_endpoint_resource_foundation(
        capabilities=capabilities,
        providers=providers,
        now=NOW,
    )
    reasoner = Reasoner(proposal)
    return (
        GovernedResourceConversationIntentResolver(
            interpreter=ReasonedResourceInquiryInterpreter(reasoner),
            planner=GovernedResourceInquiryPlanner(
                registry=capabilities,
                reasoner=MetadataResourceCapabilityReasoner(),
            ),
        ),
        reasoner,
    )


def test_human_question_becomes_resource_inquiry_then_broad_capability():
    intent_resolver, reasoner = resolver(
        {
            "resource_type": "endpoint",
            "resource_selector": {"hostname": "AOT-50282"},
            "requested_facts": ["last logged in user"],
        }
    )

    intent = intent_resolver.resolve(
        text="Who is logged into AOT-50282?",
        principal=principal(),
    )

    assert intent is not None
    assert intent.capability_name == "endpoint.device.search"
    assert intent.arguments == {
        "hostname": "AOT-50282",
        "requested_facts": ("last logged in user",),
        "result_intent": "summary",
        "completeness_requirement": "sufficient",
    }
    assert intent.execution_mode == "deterministic"
    assert intent.permission_mode == "observe"
    assert reasoner.calls == [
        {
            "text": "Who is logged into AOT-50282?",
            "organization_id": "aot",
            "client_id": None,
        }
    ]
    # The language reasoner never receives a Datto/provider selection.
    assert "datto" not in repr(reasoner.calls).lower()


def test_language_reasoner_cannot_select_provider_or_capability():
    intent_resolver, _ = resolver(
        {
            "resource_type": "endpoint",
            "resource_selector": {"hostname": "AOT-50282"},
            "requested_facts": ["last logged in user"],
            "provider": "datto_rmm",
            "capability_name": "datto_rmm.device.search",
        }
    )

    with pytest.raises(PermissionError, match="provider/execution selection"):
        intent_resolver.resolve(
            text="Who is logged into AOT-50282?",
            principal=principal(),
        )


def test_language_reasoner_cannot_smuggle_provider_through_selector():
    intent_resolver, _ = resolver(
        {
            "resource_type": "endpoint",
            "resource_selector": {
                "hostname": "AOT-50282",
                "provider_id": "datto_rmm",
            },
            "requested_facts": ["last logged in user"],
        }
    )

    with pytest.raises(PermissionError, match="resource selector"):
        intent_resolver.resolve(
            text="Who is logged into AOT-50282?",
            principal=principal(),
        )


def test_language_reasoner_cannot_smuggle_nested_selector_operators():
    intent_resolver, _ = resolver(
        {
            "resource_type": "endpoint",
            "resource_selector": {"hostname": {"exact": "AOT-50282"}},
            "requested_facts": ["last logged in user"],
        }
    )

    with pytest.raises(ValueError, match="scalar strings"):
        intent_resolver.resolve(
            text="Who is logged into AOT-50282?",
            principal=principal(),
        )


def test_identifier_prefix_cannot_be_inferred_as_site_or_tenant_scope():
    intent_resolver, _ = resolver(
        {
            "resource_type": "endpoint",
            "resource_selector": {
                "hostname": "AOT-50282",
                "site": "aot",
            },
            "requested_facts": ["last logged in user"],
        }
    )

    with pytest.raises(ValueError, match="grounded in identifiers explicitly supplied"):
        intent_resolver.resolve(
            text="Who is logged into AOT-50282?",
            principal=principal(),
        )


def test_explicit_site_selector_is_allowed_when_human_supplies_it():
    intent_resolver, _ = resolver(
        {
            "resource_type": "endpoint",
            "resource_selector": {
                "hostname": "AOT-50282",
                "site": "Customer-B",
            },
            "requested_facts": ["last logged in user"],
        }
    )

    intent = intent_resolver.resolve(
        text="Who is logged into AOT-50282 at site Customer-B?",
        principal=principal(),
    )

    assert intent is not None
    assert intent.arguments["site"] == "Customer-B"


def test_language_reasoner_cannot_turn_read_question_into_execute_authority():
    intent_resolver, _ = resolver(
        {
            "resource_type": "endpoint",
            "resource_selector": {"hostname": "AOT-50282"},
            "requested_facts": ["last logged in user"],
            "permission_mode": "execute",
        }
    )

    with pytest.raises(PermissionError, match="read-only"):
        intent_resolver.resolve(
            text="Who is logged into AOT-50282?",
            principal=principal(),
        )


@pytest.mark.parametrize(
    ("question", "actor"),
    (
        ("Which service catalog services does Jason manage?", "Jason"),
        ("Which devices does Example-Team monitor?", "Example-Team"),
        ("Which backups does Example-Account host?", "Example-Account"),
    ),
)
def test_collection_actor_is_not_a_grounded_resource_name(question, actor):
    # Mentioning the actor who manages a collection does not identify
    # an individual resource in that collection.
    reasoner = Reasoner(
        {
            "resource_type": "service",
            "resource_selector": {"name": actor},
            "requested_facts": ["service"],
        }
    )
    interpreter = ReasonedResourceInquiryInterpreter(reasoner)
    with pytest.raises(ValueError, match="grounded in identifiers explicitly supplied"):
        interpreter.interpret(text=question, principal=principal())


@pytest.mark.parametrize("question,actor,fact", [
    ("What devices does Example-Team have?", "Example-Team", "devices"),
    ("Which CPUs does Example-Team have?", "Example-Team", "devices"),
    ("What CPU does Example-Team manage?", "Example-Team", "CPU"),
    ("What CPU does Example-Team have?", "Example-Team", "operating system"),
    ("What CPU does Example-Team have and which devices does it manage?", "Example-Team", "CPU"),
])
def test_scalar_fact_subject_does_not_relax_collection_or_mismatched_requests(question, actor, fact):
    from orchestrator.semantic_fact_resolver import SemanticFactResolver
    reasoner = Reasoner({"resource_type": "endpoint", "resource_selector": {"name": actor},
                         "requested_facts": [fact]})
    interpreter = ReasonedResourceInquiryInterpreter(reasoner, fact_resolver=SemanticFactResolver())
    with pytest.raises(ValueError, match="grounded in identifiers explicitly supplied"):
        interpreter.interpret(text=question, principal=principal())


def test_explicit_named_resource_accepts_sentence_terminal_period():
    reasoner = Reasoner(
        {
            "resource_type": "service",
            "resource_selector": {"name": "Desktop Monitoring"},
            "requested_facts": ["description"],
            "result_intent": "inspect",
        }
    )
    inquiry = ReasonedResourceInquiryInterpreter(reasoner).interpret(
        text="Show details for the service named Desktop Monitoring.",
        principal=principal(),
    )
    assert inquiry is not None
    assert inquiry.resource_selector == {"name": "Desktop Monitoring"}
    assert inquiry.requested_facts == ("description",)


def test_explicit_named_target_can_share_the_managing_actor_name():
    reasoner = Reasoner(
        {
            "resource_type": "service",
            "resource_selector": {"name": "Jason"},
            "requested_facts": ["description"],
        }
    )
    inquiry = ReasonedResourceInquiryInterpreter(reasoner).interpret(
        text="Does Jason manage the service named Jason?",
        principal=principal(),
    )
    assert inquiry is not None
    assert inquiry.resource_selector == {"name": "Jason"}


def test_terminal_punctuation_does_not_make_part_of_dotted_hostname_a_target():
    reasoner = Reasoner(
        {
            "resource_type": "endpoint",
            "resource_selector": {"hostname": "AOT-50282"},
            "requested_facts": ["operating system"],
        }
    )
    with pytest.raises(ValueError, match="grounded in identifiers explicitly supplied"):
        ReasonedResourceInquiryInterpreter(reasoner).interpret(
            text="What OS runs on AOT-50282.branch?",
            principal=principal(),
        )


def test_unrecognized_language_can_return_no_resource_inquiry():
    intent_resolver, _ = resolver(None)

    assert (
        intent_resolver.resolve(
            text="Tell me a joke.",
            principal=principal(),
        )
        is None
    )

def test_resource_interpreter_allows_empty_selector_for_broad_read_query() -> None:
    from orchestrator.conversation_resource_intent import ReasonedResourceInquiryInterpreter

    class EmptySelectorReasoner:
        def propose(self, **kwargs):
            return {
                "resource_type": "alert",
                "resource_selector": {},
                "requested_facts": ["open alerts"],
                "execution_mode": "deterministic",
                "permission_mode": "observe",
            }

    interpreter = ReasonedResourceInquiryInterpreter(
        reasoner=EmptySelectorReasoner()
    )

    principal = type(
        "Principal",
        (),
        {
            "organization_id": "aot",
            "client_id": None,
        },
    )()

    inquiry = interpreter.interpret(
        text="Show me open alerts",
        principal=principal,
    )

    assert inquiry is not None
    assert inquiry.resource_selector == {}
    assert inquiry.permission_mode == "observe"


def test_metadata_first_interpreter_resolves_unique_management_collection_without_reasoner():
    class Fallback:
        def __init__(self):
            self.calls = []

        def interpret(self, *, text, principal):
            self.calls.append((text, principal))
            raise AssertionError("fallback reasoner must not be called")

    fallback = Fallback()

    interpreter = MetadataFirstResourceInquiryInterpreter(
        contracts=(
            {
                "capability_name": "management.site.search",
                "resource_types": ("management_site",),
                "selector_keys": ("name", "site", "site_id"),
                "fact_hints": (
                    "site",
                    "sites",
                    "client site",
                    "managed site",
                    "site name",
                    "site identifier",
                    "site details",
                ),
                "selector_required": False,
            },
        ),
        fallback=fallback,
    )

    inquiry = interpreter.interpret(
        text="What sites are in Datto RMM?",
        principal=principal(),
    )

    assert inquiry is not None
    assert inquiry.resource_type == "management_site"
    assert inquiry.resource_selector == {}
    assert inquiry.requested_facts == ("sites",)
    assert inquiry.execution_mode == "deterministic"
    assert inquiry.permission_mode == "observe"
    assert fallback.calls == []


def test_metadata_first_interpreter_falls_back_when_selector_is_required():
    class Fallback:
        def __init__(self):
            self.calls = []

        def interpret(self, *, text, principal):
            self.calls.append((text, principal))
            return None

    fallback = Fallback()

    interpreter = MetadataFirstResourceInquiryInterpreter(
        contracts=(
            {
                "capability_name": "endpoint.software.search",
                "resource_types": ("endpoint_software", "endpoint"),
                "selector_keys": ("hostname", "name", "resource_id"),
                "fact_hints": ("software", "installed software"),
                "selector_required": True,
            },
        ),
        fallback=fallback,
    )

    result = interpreter.interpret(
        text="What software is installed on AOT-50282?",
        principal=principal(),
    )

    assert result is None
    assert len(fallback.calls) == 1


def test_metadata_first_interpreter_falls_back_on_ambiguous_metadata_match():
    class Fallback:
        def __init__(self):
            self.calls = []

        def interpret(self, *, text, principal):
            self.calls.append((text, principal))
            return None

    fallback = Fallback()

    interpreter = MetadataFirstResourceInquiryInterpreter(
        contracts=(
            {
                "capability_name": "one",
                "resource_types": ("one",),
                "selector_keys": (),
                "fact_hints": ("status",),
                "selector_required": False,
            },
            {
                "capability_name": "two",
                "resource_types": ("two",),
                "selector_keys": (),
                "fact_hints": ("status",),
                "selector_required": False,
            },
        ),
        fallback=fallback,
    )

    result = interpreter.interpret(
        text="Show status",
        principal=principal(),
    )

    assert result is None
    assert len(fallback.calls) == 1


def test_metadata_first_interpreter_resolves_unique_management_collection_without_reasoner():
    class Fallback:
        def __init__(self):
            self.calls = []

        def interpret(self, *, text, principal):
            self.calls.append((text, principal))
            raise AssertionError("fallback reasoner must not be called")

    fallback = Fallback()

    interpreter = MetadataFirstResourceInquiryInterpreter(
        contracts=(
            {
                "capability_name": "management.site.search",
                "resource_types": ("management_site",),
                "selector_keys": ("name", "site", "site_id"),
                "fact_hints": (
                    "site",
                    "sites",
                    "client site",
                    "managed site",
                    "site name",
                    "site identifier",
                    "site details",
                ),
                "selector_required": False,
            },
        ),
        fallback=fallback,
    )

    inquiry = interpreter.interpret(
        text="What sites are in Datto RMM?",
        principal=principal(),
    )

    assert inquiry is not None
    assert inquiry.resource_type == "management_site"
    assert inquiry.resource_selector == {}
    assert inquiry.requested_facts == ("sites",)
    assert inquiry.execution_mode == "deterministic"
    assert inquiry.permission_mode == "observe"
    assert fallback.calls == []


def test_metadata_first_interpreter_falls_back_when_selector_is_required():
    class Fallback:
        def __init__(self):
            self.calls = []

        def interpret(self, *, text, principal):
            self.calls.append((text, principal))
            return None

    fallback = Fallback()

    interpreter = MetadataFirstResourceInquiryInterpreter(
        contracts=(
            {
                "capability_name": "endpoint.software.search",
                "resource_types": ("endpoint_software", "endpoint"),
                "selector_keys": ("hostname", "name", "resource_id"),
                "fact_hints": ("software", "installed software"),
                "selector_required": True,
            },
        ),
        fallback=fallback,
    )

    result = interpreter.interpret(
        text="What software is installed on AOT-50282?",
        principal=principal(),
    )

    assert result is None
    assert len(fallback.calls) == 1


def test_metadata_first_interpreter_falls_back_on_ambiguous_metadata_match():
    class Fallback:
        def __init__(self):
            self.calls = []

        def interpret(self, *, text, principal):
            self.calls.append((text, principal))
            return None

    fallback = Fallback()

    interpreter = MetadataFirstResourceInquiryInterpreter(
        contracts=(
            {
                "capability_name": "one",
                "resource_types": ("one",),
                "selector_keys": (),
                "fact_hints": ("status",),
                "selector_required": False,
            },
            {
                "capability_name": "two",
                "resource_types": ("two",),
                "selector_keys": (),
                "fact_hints": ("status",),
                "selector_required": False,
            },
        ),
        fallback=fallback,
    )

    result = interpreter.interpret(
        text="Show status",
        principal=principal(),
    )

    assert result is None
    assert len(fallback.calls) == 1


def test_metadata_first_distinguishes_summary_from_complete_enumeration():
    class ForbiddenFallback:
        def interpret(self, **kwargs):
            raise AssertionError("fallback must not be called")

    interpreter = MetadataFirstResourceInquiryInterpreter(
        contracts=(
            {
                "capability_name": "management.site.search",
                "resource_types": ("management_site",),
                "selector_keys": ("name", "site", "site_id"),
                "fact_hints": ("site", "sites", "managed site"),
                "selector_required": False,
            },
        ),
        fallback=ForbiddenFallback(),
    )

    summary = interpreter.interpret(
        text="What sites are in Datto RMM?",
        principal=principal(),
    )

    listing = interpreter.interpret(
        text="Please list the sites in Datto RMM",
        principal=principal(),
    )

    assert summary.result_intent == "summary"
    assert summary.completeness_requirement == "sufficient"

    assert listing.result_intent == "enumerate"
    assert listing.completeness_requirement == "complete"


def test_metadata_first_count_requires_complete_collection():
    class ForbiddenFallback:
        def interpret(self, **kwargs):
            raise AssertionError("fallback must not be called")

    interpreter = MetadataFirstResourceInquiryInterpreter(
        contracts=(
            {
                "capability_name": "management.site.search",
                "resource_types": ("management_site",),
                "selector_keys": ("name", "site", "site_id"),
                "fact_hints": ("site", "sites", "managed site"),
                "selector_required": False,
            },
        ),
        fallback=ForbiddenFallback(),
    )

    inquiry = interpreter.interpret(
        text="How many sites are in Datto RMM?",
        principal=principal(),
    )

    assert inquiry.result_intent == "count"
    assert inquiry.completeness_requirement == "complete"



def test_metadata_first_normalizes_complete_collection_fact_aliases():
    class ForbiddenFallback:
        def interpret(self, **kwargs):
            raise AssertionError("fallback must not be called")

    interpreter = MetadataFirstResourceInquiryInterpreter(
        contracts=(
            {
                "capability_name": "management.site.search",
                "resource_types": ("management_site",),
                "selector_keys": ("name", "site", "site_id"),
                "fact_hints": (
                    "site",
                    "sites",
                    "client site",
                    "managed site",
                ),
                "collection_fact": "sites",
                "selector_required": False,
            },
        ),
        fallback=ForbiddenFallback(),
    )

    inquiry = interpreter.interpret(
        text="List every site in Datto RMM",
        principal=principal(),
    )

    assert inquiry.requested_facts == ("sites",)
    assert inquiry.result_intent == "enumerate"
    assert inquiry.completeness_requirement == "complete"


def test_deterministic_inquiry_hints_separate_resource_identity_from_incidental_facts():
    class ForbiddenFallback:
        def interpret(self, **kwargs):
            raise AssertionError("fallback must not be called")

    interpreter = MetadataFirstResourceInquiryInterpreter(
        contracts=(
            {
                "capability_name": "management.alert.search",
                "resource_types": ("alert",),
                "selector_keys": ("site", "site_id", "status", "severity", "priority"),
                "fact_hints": (
                    "alert",
                    "alerts",
                    "open alert",
                    "open alerts",
                    "severity",
                    "priority",
                    "status",
                    "message",
                ),
                "collection_fact": "alerts",
                "selector_required": False,
            },
            {
                "capability_name": "management.site.search",
                "resource_types": ("management_site",),
                "selector_keys": ("name", "site", "site_id"),
                "fact_hints": (
                    "site",
                    "sites",
                    "client site",
                    "managed site",
                    "site name",
                    "site identifier",
                    "site details",
                ),
                "collection_fact": "sites",
                "selector_required": False,
            },
        ),
        fallback=ForbiddenFallback(),
    )

    inquiry = interpreter.interpret(
        text="List every site in Datto RMM",
        principal=principal(),
    )

    assert inquiry is not None
    assert inquiry.resource_type == "management_site"
    assert inquiry.requested_facts == ("sites",)
    assert inquiry.result_intent == "enumerate"
    assert inquiry.completeness_requirement == "complete"


def test_reasoned_requested_facts_can_be_normalized_to_canonical_vocabulary():
    from orchestrator.canonical_fact_vocabulary import DEFAULT_CANONICAL_FACT_VOCABULARY

    class CanonicalFactReasoner:
        def __init__(self, fact):
            self.fact = fact

        def propose(self, *, text, organization_id, client_id):
            return {
                "resource_type": "endpoint",
                "resource_selector": {"hostname": "AOT-50282"},
                "requested_facts": [self.fact],
                "execution_mode": "deterministic",
                "permission_mode": "observe",
                "result_intent": "summary",
                "completeness_requirement": "sufficient",
            }

    for human_fact, expected in (
        ("processor", "processor model"),
        ("CPU", "processor model"),
        ("RAM", "total memory"),
        ("memore", "total memory"),
        ("Windows Display Version", "operating system display version"),
    ):
        interpreter = ReasonedResourceInquiryInterpreter(
            CanonicalFactReasoner(human_fact),
            fact_vocabulary=DEFAULT_CANONICAL_FACT_VOCABULARY,
        )
        inquiry = interpreter.interpret(
            text=f"What is the {human_fact} for AOT-50282?",
            principal=principal(),
        )
        assert inquiry is not None
        assert inquiry.requested_facts == (expected,)


def test_reasoned_resource_interpreter_uses_injected_registry_first_fact_resolver():
    from orchestrator.semantic_fact_resolver import SemanticFactResolver
    from orchestrator.semantic_knowledge_seed import build_trusted_semantic_registry

    class CpuReasoner:
        def propose(self, *, text, organization_id, client_id):
            return {
                "resource_type": "endpoint",
                "resource_selector": {"hostname": "AOT-50282"},
                "requested_facts": ["CPU"],
                "result_intent": "summary",
                "completeness_requirement": "sufficient",
                "permission_mode": "observe",
            }

    interpreter = ReasonedResourceInquiryInterpreter(
        reasoner=CpuReasoner(),
        fact_resolver=SemanticFactResolver(
            registry=build_trusted_semantic_registry(),
            legacy_vocabulary=None,
        ),
    )
    inquiry = interpreter.interpret(
        text="What CPU does AOT-50282 have?",
        principal=BoundConversationPrincipal(
            principal_id="person-al",
            organization_id="aot",
            client_id=None,
        ),
    )

    assert inquiry is not None
    assert inquiry.requested_facts == ("processor model",)
    assert inquiry.evidence_contexts == {
        "processor model": ("processor", "hardware_inventory")
    }


def test_scalar_fact_question_plans_existing_governed_read_for_named_endpoint():
    from orchestrator.semantic_fact_resolver import SemanticFactResolver
    capabilities = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    providers = ExecutionProviderRegistryService(registry=InMemoryExecutionProviderRegistry())
    register_endpoint_resource_foundation(capabilities=capabilities, providers=providers, now=NOW)
    interpreter = ReasonedResourceInquiryInterpreter(
        reasoner=Reasoner({"resource_type": "endpoint", "resource_selector": {"hostname": "AOT-50282"},
                           "requested_facts": ["CPU"], "permission_mode": "observe"}),
        fact_resolver=SemanticFactResolver(),
    )
    resolver = GovernedResourceConversationIntentResolver(
        interpreter=interpreter,
        planner=GovernedResourceInquiryPlanner(registry=capabilities, reasoner=MetadataResourceCapabilityReasoner()),
    )
    intent = resolver.resolve(text="What CPU does AOT-50282 have?", principal=principal())
    assert intent.capability_name == "endpoint.audit.read"
    assert intent.arguments["hostname"] == "AOT-50282"
    assert intent.arguments["requested_facts"] == ("processor model",)
    assert intent.permission_mode == "observe"


def test_scalar_fact_exception_cannot_grant_execution_authority():
    from orchestrator.semantic_fact_resolver import SemanticFactResolver
    capabilities = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    providers = ExecutionProviderRegistryService(registry=InMemoryExecutionProviderRegistry())
    register_endpoint_resource_foundation(capabilities=capabilities, providers=providers, now=NOW)
    interpreter = ReasonedResourceInquiryInterpreter(
        reasoner=Reasoner({"resource_type": "endpoint", "resource_selector": {"hostname": "AOT-50282"},
                           "requested_facts": ["CPU"], "permission_mode": "execute"}),
        fact_resolver=SemanticFactResolver(),
    )
    resolver = GovernedResourceConversationIntentResolver(
        interpreter=interpreter,
        planner=GovernedResourceInquiryPlanner(registry=capabilities, reasoner=MetadataResourceCapabilityReasoner()),
    )
    with pytest.raises(PermissionError, match="read-only"):
        resolver.resolve(text="What CPU does AOT-50282 have?", principal=principal())


@pytest.mark.parametrize("question", [
    "What kind of CPU does AOT-50282 have?",
    "What type of CPU does AOT-50282 have?",
])
def test_reasoned_fallback_accepts_explicit_scalar_fact_qualifier(question):
    from orchestrator.semantic_fact_resolver import SemanticFactResolver
    interpreter = ReasonedResourceInquiryInterpreter(
        reasoner=Reasoner({"resource_type": "endpoint", "resource_selector": {"hostname": "AOT-50282"},
                           "requested_facts": ["CPU"], "permission_mode": "observe"}),
        fact_resolver=SemanticFactResolver(),
    )
    inquiry = interpreter.interpret(text=question, principal=principal())
    assert inquiry.resource_selector == {"hostname": "AOT-50282"}
    assert inquiry.requested_facts == ("processor model",)
    assert inquiry.permission_mode == "observe"


@pytest.mark.parametrize("question,expected", [
    ("What kind of CPU does AOT-50282 have?", "processor model"),
    ("What graphics cards does AOT-50282 have?", "display adapters"),
    ("What graphics card does AOT-50282 have?", "display adapters"),
])
def test_general_named_endpoint_questions_use_existing_grounded_read(question, expected):
    from orchestrator.canonical_fact_vocabulary import DEFAULT_CANONICAL_FACT_VOCABULARY
    from orchestrator.grounded_semantic_resource_interpreter import GroundedSemanticResourceInquiryInterpreter
    from orchestrator.semantic_fact_resolver import SemanticFactResolver

    capabilities = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    providers = ExecutionProviderRegistryService(registry=InMemoryExecutionProviderRegistry())
    register_endpoint_resource_foundation(capabilities=capabilities, providers=providers, now=NOW)
    contracts = ({"capability_name": "endpoint.audit.read", "resource_types": ("endpoint_audit", "endpoint"),
                  "selector_keys": ("hostname", "name", "resource_id", "site"), "selector_required": True,
                  "fact_hints": (), "canonical_facts": ("processor model", "display adapters")},)

    class NoFallback:
        def interpret(self, **kwargs):
            raise AssertionError("existing deterministic path should handle the request")

    interpreter = GroundedSemanticResourceInquiryInterpreter(
        contracts=contracts, fallback=NoFallback(), fact_vocabulary=DEFAULT_CANONICAL_FACT_VOCABULARY,
        fact_resolver=SemanticFactResolver(),
    )
    resolver = GovernedResourceConversationIntentResolver(
        interpreter=interpreter,
        planner=GovernedResourceInquiryPlanner(registry=capabilities, reasoner=MetadataResourceCapabilityReasoner()),
    )
    if expected == "display adapters":
        from orchestrator.teams_conversation_flow import ConversationGuidanceRequiredError
        inquiry = interpreter.interpret(text=question, principal=principal())
        assert inquiry.resource_selector == {"hostname": "AOT-50282"}
        assert inquiry.requested_facts == (expected,)
        with pytest.raises(ConversationGuidanceRequiredError, match="resource_target_ambiguous"):
            resolver.resolve(text=question, principal=principal())
        return
    intent = resolver.resolve(text=question, principal=principal())
    assert intent.capability_name == "endpoint.audit.read"
    assert intent.arguments["hostname"] == "AOT-50282"
    assert intent.arguments["requested_facts"] == (expected,)
    assert intent.permission_mode == "observe"


@pytest.mark.parametrize("subject", ["AOT-50282", "Example-Team-2"])
def test_legacy_direct_resolver_clarifies_actor_shaped_collection_without_read(subject):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from orchestrator.semantic_fact_resolver import SemanticFactResolver
    from orchestrator.teams_conversation_flow import ConversationGuidanceRequiredError
    inquiry = SimpleNamespace(resource_selector={"hostname": subject}, requested_facts=("display adapters",),
                              execution_mode="deterministic", permission_mode="observe")
    interpreter = SimpleNamespace(fact_resolver=SemanticFactResolver(), interpret=lambda **kwargs: inquiry)
    planner = Mock()
    resolver = GovernedResourceConversationIntentResolver(interpreter=interpreter, planner=planner)
    with pytest.raises(ConversationGuidanceRequiredError, match="resource_target_ambiguous"):
        resolver.resolve(text=f"What graphics cards does {subject} have?", principal=principal())
    planner.plan.assert_not_called()


def test_legacy_direct_resolver_accepts_explicitly_named_target():
    from types import SimpleNamespace
    from unittest.mock import Mock
    from orchestrator.semantic_fact_resolver import SemanticFactResolver
    inquiry = SimpleNamespace(resource_selector={"hostname": "AOT-50282"}, requested_facts=("display adapters",),
                              execution_mode="deterministic", permission_mode="observe")
    interpreter = SimpleNamespace(fact_resolver=SemanticFactResolver(), interpret=lambda **kwargs: inquiry)
    step = SimpleNamespace(capability_name="endpoint.audit.read", arguments={"hostname": "AOT-50282"})
    planner = Mock()
    planner.plan.return_value = SimpleNamespace(steps=(step,))
    resolver = GovernedResourceConversationIntentResolver(interpreter=interpreter, planner=planner)
    result = resolver.resolve(text="What graphics cards does the workstation named AOT-50282 have?", principal=principal())
    assert result.capability_name == "endpoint.audit.read"
    assert result.permission_mode == "observe"


@pytest.mark.parametrize("selectors,fact", [
    ({"hostname": "Example-Team-2"}, "unregistered fact"),
    ({"hostname": "Example-Team-2", "site": "SITE-1"}, "display adapters"),
])
def test_legacy_actor_guard_handles_unknown_facts_and_multiple_selectors(selectors, fact):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from orchestrator.semantic_fact_resolver import SemanticFactResolver
    from orchestrator.teams_conversation_flow import ConversationGuidanceRequiredError
    inquiry = SimpleNamespace(resource_selector=selectors, requested_facts=(fact,),
                              execution_mode="deterministic", permission_mode="observe")
    interpreter = SimpleNamespace(fact_resolver=SemanticFactResolver(), interpret=lambda **kwargs: inquiry)
    planner = Mock()
    resolver = GovernedResourceConversationIntentResolver(interpreter=interpreter, planner=planner)
    with pytest.raises(ConversationGuidanceRequiredError, match="resource_target_ambiguous"):
        resolver.resolve(text="What graphics cards does Example-Team-2 have at SITE-1?", principal=principal())
    planner.plan.assert_not_called()
