"""Ground selector-only open-world resources using Jason's existing binder.

The language model receives no provider identity and cannot manufacture a selector.
A selector value must survive GroundedConversationIntentBuilder validation, which
permits only exact human-message literals or verified conversation entities.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Mapping

from .dynamic_conversation_intent import (
    DynamicIntentBindingError,
    GroundedConversationIntentBuilder,
)
from .dynamic_conversation_kernel import (
    DynamicCapabilityRequirement,
    DynamicConversationContext,
    DynamicConversationPlan,
    OfferedConversationCapability,
)
from .open_world_query_planning import (
    OpenWorldQueryPlan,
)
from .open_world_schema import (
    DiscoveredResourceSchema,
    GroundedSearchFilter,
    OpenWorldResourceCatalog,
    SEARCH_FIELDS,
    SelectorReference,
)
from .teams_conversation_flow import (
    ConversationIntent,
)


class OpenWorldSelectorGroundingError(
    RuntimeError
):
    pass


@dataclass(frozen=True, slots=True)
class OpenWorldSelectorGrounding:
    catalog: OpenWorldResourceCatalog
    enrichment_selectors: Mapping[str, SelectorReference]
    selectors_by_handle: Mapping[str, SelectorReference]


@dataclass(frozen=True, slots=True)
class OpenWorldGroundedSelectorResolver:
    builder: GroundedConversationIntentBuilder

    def ground(
        self,
        *,
        human_text: str,
        context: DynamicConversationContext,
        catalog: OpenWorldResourceCatalog,
    ) -> OpenWorldSelectorGrounding:
        eligible = []
        enrichment_selectors = {}
        selectors_by_handle = {}

        active_entity_refs = tuple(
            dict.fromkeys(
                str(ref)
                for ref
                in context.active_entity_refs.values()
                if str(ref).strip()
            )
        )

        grouped = {}

        for resource in catalog.resources:
            # A rejected filter must not leave a collection eligible for
            # an unfiltered read. Admit these collections after grounding.
            if resource.collection_supported and resource.capability_name not in SEARCH_FIELDS:
                eligible.append(resource)

            # Aliases for one search must share a single grounding decision.
            # Keep different providers, key sets and identity policies isolated.
            key = (
                (resource.provider_id, resource.capability_name)
                if resource.capability_name in SEARCH_FIELDS else resource.resource_type,
                tuple(resource.selector_keys),
                tuple(sorted(resource.selector_source_policy)),
            )

            if not resource.selector_keys:
                continue

            grouped.setdefault(
                key,
                [],
            ).append(
                resource
            )

        for (_, selector_keys, _), resources in grouped.items():
            representative = resources[0]
            resource_type = ", ".join(dict.fromkeys(r.resource_type for r in resources))

            capability = (
                OfferedConversationCapability(
                    capability_id=(
                        representative.resource_handle
                    ),
                    description=(
                        "Ground one selector for governed "
                        f"resource type {resource_type}. Bind only an explicitly identified record, "
                        "not the provider name or collection type. For an unfiltered collection "
                        "request, leave all selectors empty."
                    ),
                    provider=None,
                    input_schema={
                        "selector_keys": (
                            selector_keys
                        ),
                        "selector_source_policy": {
                            key: policy
                            for key, policy
                            in representative.selector_source_policy
                        },
                    },
                    output_schema={},
                    permission_mode="observe",
                    risk="low",
                )
            )

            plan = DynamicConversationPlan(
                outcome="plan",
                requirements=(
                    DynamicCapabilityRequirement(
                        capability_id=(
                            representative.resource_handle
                        ),
                        purpose=human_text,
                        entity_refs=(
                            active_entity_refs
                        ),
                    ),
                ),
            )

            try:
                intent = self.builder.build(
                    text=human_text,
                    context=context,
                    plan=plan,
                    capabilities=(
                        capability,
                    ),
                )
            except DynamicIntentBindingError:
                # A candidate resource whose selector cannot be safely
                # grounded is simply ineligible for this turn. One rejected
                # candidate must not abort other independently executable
                # governed resources. Remove any provisionally eligible collections too.
                eligible = [item for item in eligible if item not in resources]
                continue

            if not isinstance(
                intent,
                ConversationIntent,
            ):
                continue

            bindings = [
                (key, str(intent.arguments[key]).strip())
                for key in selector_keys if key in intent.arguments
            ]
            for resource in resources:
                allowed = SEARCH_FIELDS.get(resource.capability_name)
                if allowed is not None:
                    if not bindings and resource.collection_supported:
                        eligible.append(resource)
                        continue
                    if len(bindings) != 1:
                        continue
                    key, value = bindings[0]
                    if key not in allowed or not value:
                        continue
                    selector = GroundedSearchFilter(key, value)
                    eligible.append(resource)
                else:
                    values = {value for _, value in bindings if value}
                    if len(values) != 1:
                        continue
                    selector = values.pop()
                    if not resource.collection_supported:
                        eligible.append(resource)

                selectors_by_handle[resource.resource_handle] = selector
                enrichment_selectors[resource.resource_handle] = selector

        if not eligible:
            raise OpenWorldSelectorGroundingError(
                "no executable governed resources "
                "are available for this information turn"
            )

        return OpenWorldSelectorGrounding(
            catalog=OpenWorldResourceCatalog(
                resources=tuple(
                    eligible
                )
            ),
            enrichment_selectors=(
                enrichment_selectors
            ),
            selectors_by_handle=(
                selectors_by_handle
            ),
        )

    def bind_plan(
        self,
        *,
        plan: OpenWorldQueryPlan,
        catalog: OpenWorldResourceCatalog,
        selectors_by_handle: Mapping[str, SelectorReference],
    ) -> OpenWorldQueryPlan:
        resources = {
            resource.resource_handle: resource
            for resource in catalog.resources
        }

        bound_sources = []

        for source in plan.sources:
            resource = resources.get(
                source.resource_handle
            )

            if resource is None:
                raise OpenWorldSelectorGroundingError(
                    "planned resource is not "
                    "eligible for this turn"
                )

            selector = (
                selectors_by_handle.get(
                    source.resource_handle
                )
            )

            if not resource.collection_supported and (
                not selector or (isinstance(selector, str) and not selector.strip())
            ):
                raise OpenWorldSelectorGroundingError(
                    "selector-only planned resource "
                    "has no grounded selector"
                )

            bound_sources.append(
                replace(
                    source,
                    selector_reference=(
                        selector
                    ),
                )
            )

        return replace(
            plan,
            sources=tuple(
                bound_sources
            ),
        )
