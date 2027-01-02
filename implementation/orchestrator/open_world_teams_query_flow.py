"""Open-world governed information-query front door for Teams.

Operational information is classified before the legacy Conversation Kernel.
The classification is explicitly independent of whether a requested field was
already known to Jason.

Information path:
  classify
  -> discover resources
  -> governed structural enrichment
  -> plan over discovered fields
  -> governed operational reads
  -> deterministic relational execution
  -> deterministic rendering

Ordinary conversation falls through unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import os
import re
import sys
from typing import Any

from usage_attribution.factories import human_attribution, unknown_attribution
from usage_attribution.runtime_context import bind_attribution_context

from .dynamic_conversation_kernel import (
    DynamicConversationContext,
)
from .open_world_discovery import (
    OpenWorldResourceDiscovery,
)
from .open_world_enrichment import (
    OpenWorldCatalogEnricher,
)
from .open_world_execution import (
    OpenWorldExecutionCoordinator,
)
from .open_world_query_planning import (
    OpenWorldQueryPlanner,
)
from .open_world_schema import (GroundedSearchFilter, SEARCH_FIELDS, explicit_collection_request,
                                explicit_named_lookup)
from .open_world_selector_grounding import (
    OpenWorldGroundedSelectorResolver,
    OpenWorldSelectorGrounding,
)
from .open_world_semantic_mapping import (
    OpenWorldSemanticMapper,
    OpenWorldSemanticResolution,
)
from .teams_conversation_experience import (
    BoundTeamsConversationIntentExecutor,
    TeamsConversationExperienceResult,
)
from .teams_conversation_flow import (
    TeamsConversationRequest,
)
from .universal_teams_query_flow import (
    render_governed_query_result,
)


class OpenWorldUnsupportedInformation(
    RuntimeError
):
    pass


_PURE_ACKNOWLEDGMENT = re.compile(
    r"(?:thanks|thank you)(?: (?:very much|so much|a lot|for (?:the|your) help))?[.!]*",
    re.IGNORECASE,
)


def _load_or_create_context(
    *,
    context_store,
    principal,
    identity,
) -> DynamicConversationContext:
    """Load bounded verified context without depending on a fallback implementation."""

    existing = context_store.get(
        organization_id=(
            principal.organization_id
        ),
        principal_id=(
            principal.principal_id
        ),
        conversation_id=(
            identity.conversation_id
        ),
    )

    if existing is not None:
        return existing

    return DynamicConversationContext(
        conversation_id=(
            identity.conversation_id
        ),
        principal_id=(
            principal.principal_id
        ),
        organization_id=(
            principal.organization_id
        ),
    )


@dataclass(frozen=True, slots=True)
class OpenWorldTeamsQueryFlow:
    # Generic composition contract. Runtime application layers may use this
    # marker to recognize that governed information handling is already fully
    # composed and must not be wrapped a second time.
    governed_information_front_door = True
    fallback: Any
    context_store: Any
    discovery: OpenWorldResourceDiscovery
    enricher: OpenWorldCatalogEnricher
    classifier: OpenWorldSemanticMapper
    selector_grounder: OpenWorldGroundedSelectorResolver
    planner: OpenWorldQueryPlanner
    coordinator: OpenWorldExecutionCoordinator
    provider_ids: frozenset[str] | None = None

    def handle(
        self,
        request: TeamsConversationRequest,
    ) -> TeamsConversationExperienceResult:
        question = request.text.strip()

        if not question:
            return self.fallback.handle(
                request
            )

        stage = "resource_discovery"
        correlation_id = None
        executor = None

        try:
            # Allocate a trace identifier before any model-backed classification.
            # A correlation identifier grants no authority. It lets later governed
            # identity binding connect pre-identity resource consumption to the same
            # turn without pretending Jason already knows who the actor is.
            correlation_id = (
                self.fallback.request_factory
                .new_correlation_id()
            )

            principal = None
            if self.provider_ids is not None:
                stage = "identity_binding"
                principal = self.fallback.identity_binder.bind(request.identity)
                if principal is None:
                    raise PermissionError("Missing governed Teams identity")
                if principal.organization_id != "aot" or principal.client_id is not None:
                    return self.fallback.handle(request)
                if _PURE_ACKNOWLEDGMENT.fullmatch(question):
                    response_text = "You're welcome."
                    stage = "acknowledgment_delivery"
                    message_id = self.fallback.transport.send(
                        conversation_id=request.identity.conversation_id,
                        text=response_text,
                        correlation_id=correlation_id,
                    )
                    return TeamsConversationExperienceResult(
                        response_text=response_text, transport_message_id=str(message_id),
                        correlation_id=correlation_id,
                    )

            stage = "resource_discovery"
            base_catalog = self.discovery.discover()

            if self.provider_ids is not None:
                # Discovery hides pilot providers that resolution may still use.
                # Require a unique registered destination before any probe.
                owners: dict[str, set[str]] = {}
                for provider in self.discovery.providers.list_all():
                    for capability in provider.capabilities:
                        owners.setdefault(capability, set()).add(provider.provider_id)
                base_catalog = replace(base_catalog, resources=tuple(
                    item for item in base_catalog.resources
                    if item.provider_id in self.provider_ids
                    and owners.get(item.capability_name) == {item.provider_id}
                ))

            stage = "classification"

            provisional = unknown_attribution(
                organization_id=(
                    os.getenv("JASON_ORGANIZATION_ID", "aot").strip()
                    or "aot"
                ),
                correlation_id=correlation_id,
                request_id=request.identity.message_id,
                source_channel="teams",
                purpose="Classify Teams turn for governed information handling",
                capability="conversation.classify",
                workflow_id=request.identity.conversation_id,
            )

            # An exact, unique registry-backed whole-count request needs no
            # model nomination or selector guessing. It still enters the same
            # identity-bound governed planner/executor below.
            explicit_counts = (tuple(item.resource_handle for item in base_catalog.resources
                                     if explicit_collection_request(question, item, count=True))
                               if self.provider_ids is not None else ())
            deterministic_count = len(explicit_counts) == 1
            lookup_question = question
            prefix = _PURE_ACKNOWLEDGMENT.match(question)
            if prefix and prefix.end() < len(question) and prefix.group()[-1:] in (".", "!"):
                if question[prefix.end():prefix.end()+1].isspace():
                    lookup_question = question[prefix.end():].lstrip()
            named_requests = (tuple((item, literal) for item in base_catalog.resources
                                    if (literal := explicit_named_lookup(lookup_question, item)) is not None)
                              if self.provider_ids is not None else ())
            registered_named = (self.discovery.registered_named_intents(lookup_question, provider_ids=self.provider_ids)
                                if self.provider_ids is not None else frozenset())
            unsafe_registered = {entry[:3] for entry in registered_named if entry[3] is None}
            deterministic_named = bool(named_requests or any(entry[3] is not None for entry in registered_named))
            required_relational_resource = None
            if unsafe_registered and not deterministic_named:
                eligible = {item.resource_handle for item in base_catalog.resources
                            if (item.provider_id, item.capability_name, item.resource_type) in unsafe_registered}
                if len(unsafe_registered) != 1 or len(eligible) != 1:
                    raise OpenWorldUnsupportedInformation("Ambiguous or unavailable registered named lookup")
                required_relational_resource = next(iter(eligible))
            named_filter = None
            if deterministic_named:
                if len(named_requests) != 1 or deterministic_count:
                    raise OpenWorldUnsupportedInformation("Ambiguous named lookup")
                resource, literal = named_requests[0]
                if registered_named != {(resource.provider_id, resource.capability_name, resource.resource_type, literal)}:
                    raise OpenWorldUnsupportedInformation("Ambiguous or unavailable registered named lookup")
                if (resource.operation != "search" or "name" not in resource.selector_keys
                    or "name" not in SEARCH_FIELDS.get(resource.capability_name, ())
                    or dict(resource.selector_source_policy).get("name", "literal_or_verified") != "literal_or_verified"):
                    raise OpenWorldUnsupportedInformation("Named lookup has no authorized literal selector")
                named_filter = GroundedSearchFilter("name", literal)
                classification = OpenWorldSemanticResolution(
                    True, (), (resource.resource_handle,), "lookup_table",
                )
            elif deterministic_count:
                classification = OpenWorldSemanticResolution(
                    True, (), explicit_counts, "collection_count",
                )
            else:
                with bind_attribution_context(provisional):
                    classification = self.classifier.map(
                        human_text=question, catalog=base_catalog,
                    )

            if required_relational_resource is not None:
                if (not classification.information_request or classification.request_kind != "other"
                    or required_relational_resource not in classification.candidate_resources):
                    raise OpenWorldUnsupportedInformation("Qualified named lookup requires the relational planner")

            if not classification.information_request:
                print(
                    "JASON_OPEN_WORLD_BYPASS"
                    + " reason=non_information",
                    file=sys.stderr,
                    flush=True,
                )

                return self.fallback.handle(
                    request
                )

            # Once classified as operational information, the request stays
            # on the governed information path. Missing fields or downstream
            # failures must never fall back into the old closed-world kernel.
            stage = "identity_binding"

            if principal is None:
                principal = self.fallback.identity_binder.bind(request.identity)

            if principal is None:
                raise PermissionError(
                    "Teams identity is not bound to "
                    "a governed Jason principal"
                )

            if self.provider_ids is not None:
                # Bound every stage, not just the schema probe. An empty or
                # unrelated nomination must never result in a catalog-wide read.
                selected = frozenset(classification.candidate_resources)
                if not selected:
                    raise OpenWorldUnsupportedInformation("Missing reader candidates")
                if classification.request_kind in {"lookup_table", "whole_collection", "collection_count"} and len(selected) != 1:
                    raise OpenWorldUnsupportedInformation("Expected one resource")
                if classification.request_kind in {"whole_collection", "collection_count"}:
                    # Verify the exact user text selects one unfiltered registered
                    # collection independently of model nomination/empty grounding.
                    explicit = {item.resource_handle for item in base_catalog.resources
                                if explicit_collection_request(question, item,
                                    count=classification.request_kind == "collection_count")}
                    if explicit != selected:
                        raise OpenWorldUnsupportedInformation("No explicit unfiltered collection request")
                base_catalog = replace(base_catalog, resources=tuple(
                    item for item in base_catalog.resources if item.resource_handle in selected
                ))

            executor = (
                BoundTeamsConversationIntentExecutor(
                    request_factory=(
                        self.fallback.request_factory
                    ),
                    orchestrator=(
                        self.fallback.orchestrator
                    ),
                    principal=principal,
                    identity=request.identity,
                    correlation_id=correlation_id,
                )
            )

            attribution = human_attribution(
                organization_id=principal.organization_id,
                correlation_id=correlation_id,
                request_id=request.identity.message_id,
                principal_id=principal.principal_id,
                source_channel="teams",
                purpose="Resolve governed operational information",
                capability="conversation.reason",
                client_id=principal.client_id,
                email_address=principal.email_address,
                workflow_id=request.identity.conversation_id,
            )

            # Accounting/trace context only. This scope is established after Jason
            # identity binding and never participates in authority or provider choice.
            with bind_attribution_context(attribution):
                stage = "selector_grounding"

                if deterministic_named:
                    selectors = {next(iter(selected)): named_filter}
                    grounding = OpenWorldSelectorGrounding(base_catalog, selectors, selectors)
                elif deterministic_count:
                    grounding = OpenWorldSelectorGrounding(base_catalog, {}, {})
                else:
                    context = _load_or_create_context(
                        context_store=self.context_store,
                        principal=principal,
                        identity=request.identity,
                    )

                    grounding = (
                        self.selector_grounder.ground(
                            human_text=question,
                            context=context,
                            catalog=base_catalog,
                        )
                    )

                plain_lookup = False
                collection_count = False
                if self.provider_ids is not None:
                    grounded = grounding.selectors_by_handle
                    if {item.resource_handle for item in grounding.catalog.resources} != selected:
                        raise OpenWorldUnsupportedInformation("Partial grounding")
                    kind = classification.request_kind
                    collection_count = kind == "collection_count"
                    if kind in {"whole_collection", "collection_count"}:
                        if grounded or not all(item.collection_supported for item in grounding.catalog.resources):
                            raise OpenWorldUnsupportedInformation("Conflicting collection request")
                    elif not selected.issubset(grounded):
                        raise OpenWorldUnsupportedInformation("Missing search filter")
                    plain_lookup = kind == "lookup_table"
                    if plain_lookup and not isinstance(grounded.get(next(iter(selected))), GroundedSearchFilter):
                        raise OpenWorldUnsupportedInformation("Lookup requires a supported scalar filter")

                if deterministic_named:
                    catalog = grounding.catalog
                    stage = "query_planning"
                    plan = self.planner.named_lookup(catalog=catalog)
                elif collection_count:
                    # The count needs no schema probe or additional model plan.
                    # The same authorized collection executor and coverage evidence apply.
                    catalog = grounding.catalog
                    stage = "query_planning"
                    plan = self.planner.collection_count(catalog=catalog)
                else:
                    stage = "structural_enrichment"

                    catalog = self.enricher.enrich(
                        catalog=grounding.catalog,
                        executor=executor,
                        resource_handles=frozenset(classification.candidate_resources),
                        selector_references=(
                            dict(
                                grounding.enrichment_selectors
                            )
                        ),
                    )

                    stage = "query_planning"

                    plan = self.planner.plan(
                        human_text=question,
                        catalog=catalog,
                        **({"compact_columns": True} if plain_lookup else {}),
                    )

                stage = "selector_binding"

                plan = (
                    self.selector_grounder.bind_plan(
                        plan=plan,
                        catalog=catalog,
                        selectors_by_handle=(
                            grounding.selectors_by_handle
                        ),
                    )
                )

                stage = "governed_execution"

                execution = (
                    self.coordinator.execute(
                        plan=plan,
                        catalog=catalog,
                        executor=executor,
                    )
                )

                stage = "deterministic_rendering"

                response_text = (
                    render_governed_query_result(
                        result=(
                            execution.query_result
                        ),
                        answer_mode=(
                            plan.answer_mode
                        ),
                    )
                )

                coverage_complete = getattr(execution, "coverage_complete", None)
                if coverage_complete is not True:
                    notice = (
                        "Coverage is incomplete; additional records may exist."
                        if coverage_complete is False
                        else "Coverage is not verified; additional records may exist."
                    )
                    response_text = (notice + " The total cannot be verified." if collection_count
                                     else notice + "\n" + response_text)

                orchestrations = tuple(
                    execution.orchestrations
                )

            print(
                "JASON_OPEN_WORLD_SUCCESS"
                + " correlation_id="
                + str(correlation_id)
                + " sources="
                + str(len(plan.sources))
                + " joins="
                + str(
                    len(
                        plan.relational_plan.joins
                    )
                )
                + " rows="
                + str(
                    len(
                        execution.query_result.rows
                    )
                )
                + " columns="
                + str(
                    len(
                        execution.query_result.columns
                    )
                )
                + " answer_mode="
                + str(plan.answer_mode),
                file=sys.stderr,
                flush=True,
            )

        except Exception as error:
            if stage == "acknowledgment_delivery":
                raise  # Never retry a possibly delivered acknowledgment.
            # Generic operational observability. Never emit question text,
            # provider credentials, evidence values, or connector secrets.
            error_correlation = (
                correlation_id
                or "unassigned"
            )

            print(
                "JASON_OPEN_WORLD_FAILURE"
                + " stage="
                + stage
                + " exception="
                + type(error).__name__
                + " correlation_id="
                + str(error_correlation),
                file=sys.stderr,
                flush=True,
            )


            response_text = (
                "Jason could not establish that information "
                "from the currently available governed evidence."
            )

            orchestrations = (
                tuple(executor.results)
                if executor is not None
                else tuple()
            )

            if correlation_id is None:
                correlation_id = (
                    self.fallback.request_factory
                    .new_correlation_id()
                )

        message_id = (
            self.fallback.transport.send(
                conversation_id=(
                    request.identity.conversation_id
                ),
                text=response_text,
                correlation_id=(
                    correlation_id
                ),
            )
        )

        return TeamsConversationExperienceResult(
            response_text=response_text,
            transport_message_id=str(
                message_id
            ),
            correlation_id=correlation_id,
            orchestrations=orchestrations,
        )
