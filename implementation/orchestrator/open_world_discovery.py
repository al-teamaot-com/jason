"""Build a live provider-neutral resource/schema catalog from governed runtime metadata."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from .dynamic_capability_catalog import _structural_contract

from .open_world_schema import (
    DiscoveredField,
    DiscoveredResourceSchema,
    OpenWorldResourceCatalog,
    OpenWorldSchemaError,
    flatten_schema_fields,
    explicit_named_literal,
    named_lookup_tail,
)
from .query_source_discovery import (
    _csv,
    _provider_available,
    _truthy,
)


@dataclass(frozen=True, slots=True)
class OpenWorldResourceDiscovery:
    capabilities: Any
    providers: Any
    include_pilot: bool = True
    broker: Any = None

    def registered_named_intents(self, text: str, *, provider_ids: frozenset[str]):
        """Identify explicit registered aliases, even when their destination is unavailable.

        This guard grants no authority: executable resources still come only from
        the ordinary scoped discovery result. A missing or ambiguous destination
        must not let a model substitute another resource type.
        """
        owners: dict[str, set[str]] = {}
        for provider in self.providers.list_all():
            for capability in provider.capabilities:
                owners.setdefault(capability, set()).add(provider.provider_id)
        matches = set()
        for capability in self.capabilities.list_all():
            aliases = capability.metadata.get("named_lookup_aliases", {})
            if not isinstance(aliases, Mapping):
                continue
            for resource_type, labels in aliases.items():
                for provider_id in owners.get(capability.capability_name, provider_ids):
                    names = _csv(labels)
                    if named_lookup_tail(text, provider_id=provider_id, aliases=names) is not None:
                        literal = explicit_named_literal(text, provider_id=provider_id, aliases=names)
                        matches.add((provider_id, capability.capability_name, resource_type, literal))
        return frozenset(matches)

    def discover(
        self,
    ) -> OpenWorldResourceCatalog:
        providers = tuple(
            provider
            for provider in self.providers.list_all()
            if _provider_available(
                provider
            )
        )

        resources = []
        broker_contracts = {}
        broker_capability_contracts = {}
        if self.broker is not None:
            for view in self.broker.list_integrations():
                if not view.operational:
                    continue
                for resource in view.resources:
                    for item in resource.operations:
                        if item.read_only is not True:
                            continue
                        key = (view.provider_id, item.capability_name, resource.resource_type, item.kind.value)
                        broker_contracts.setdefault(key, []).append((resource, item))
                        cap_key = (view.provider_id, item.capability_name, item.kind.value)
                        broker_capability_contracts.setdefault(cap_key, []).append((resource, item))

        for capability in self.capabilities.list_all():
            lifecycle = str(
                getattr(
                    capability.lifecycle_status,
                    "value",
                    capability.lifecycle_status,
                )
            ).strip().casefold()

            if lifecycle not in {
                "active",
                "pilot",
            }:
                continue

            if (
                lifecycle == "pilot"
                and not self.include_pilot
            ):
                continue

            metadata = capability.metadata

            # Invalid selector policies cannot be treated as an unrestricted
            # selector. Use the same contract validation as capability offers.
            try:
                structural = _structural_contract(metadata)
            except ValueError:
                continue

            if not _truthy(
                metadata.get(
                    "provider_neutral",
                    "false",
                )
            ):
                continue

            if not _truthy(
                metadata.get(
                    "read_only",
                    "false",
                )
            ):
                continue

            operation = str(
                metadata.get(
                    "operation",
                    "",
                )
            ).strip().casefold()

            if operation not in {
                "read",
                "search",
            }:
                continue

            backed = tuple(
                provider
                for provider in providers
                if capability.capability_name
                in provider.capabilities
            )

            if not backed:
                continue

            resource_types = _csv(
                metadata.get(
                    "resource_types",
                    "",
                )
            )

            if not resource_types:
                continue

            selector_keys = _csv(
                metadata.get(
                    "selector_keys",
                    "",
                )
            )

            declared_policy = structural.get("selector_source_policy", {})

            raw_filter_bindings = metadata.get(
                "query_filter_bindings",
                {},
            )
            query_filter_bindings = []
            if isinstance(raw_filter_bindings, Mapping):
                for field_path, operators in raw_filter_bindings.items():
                    if not isinstance(operators, Mapping):
                        continue
                    for operator, argument_name in operators.items():
                        field = str(field_path).strip()
                        op = str(operator).strip().casefold()
                        argument = str(argument_name).strip()
                        if field and op and argument:
                            query_filter_bindings.append((field, op, argument))

            declared_fields = (
                self._declared_fields(
                    metadata
                )
            )

            for provider in backed:
                for resource_type in resource_types:
                    matches = broker_contracts.get(
                        (provider.provider_id, capability.capability_name, resource_type, operation), ()
                    )
                    # The registered capability may explicitly require a selector.
                    # Only fall back to a matching broker's collection contract
                    # when the capability has no declaration at all.
                    collection_supported = operation == "search" and (
                        structural.get("selector_required") is False
                        or (
                            "selector_required" not in metadata
                            and len(matches) == 1
                            and matches[0][1].collection_supported is True
                        )
                    )
                    policy = dict(declared_policy)
                    # Resource aliases retain the same selector protections as
                    # the provider/capability that actually executes them.
                    capability_matches = broker_capability_contracts.get(
                        (provider.provider_id, capability.capability_name, operation), ()
                    )
                    for broker_resource, broker_operation in capability_matches:
                        for selector in broker_resource.selectors:
                            if (selector.name in selector_keys
                                and selector.name in broker_operation.selector_names
                                and selector.verified_identity_required
                                and policy.get(selector.name) != "verified_canonical_only"):
                                policy[selector.name] = "verified_entity_only"
                    named_lookup_aliases = metadata.get("named_lookup_aliases", {})
                    resources.append(
                        DiscoveredResourceSchema(
                            provider_id=(
                                provider.provider_id
                            ),
                            capability_name=(
                                capability.capability_name
                            ),
                            resource_type=(
                                resource_type
                            ),
                            operation=operation,
                            collection_supported=(
                                collection_supported
                            ),
                            selector_keys=tuple(
                                selector_keys
                            ),
                            fields=declared_fields,
                            collection_aliases=_csv(metadata.get("collection_fact", "")),
                            named_lookup_aliases=_csv(named_lookup_aliases.get(resource_type, ""))
                                if isinstance(named_lookup_aliases, Mapping) else (),
                            count_collection_key=str(metadata.get("count_collection_key", "")),
                            count_identity_fields=_csv(metadata.get("count_identity_fields", "")),
                            selector_source_policy=(
                                tuple(policy.items())
                            ),
                            query_filter_bindings=tuple(
                                query_filter_bindings
                            ),
                        )
                    )

        if not resources:
            raise OpenWorldSchemaError(
                "runtime exposes no governed "
                "open-world resources"
            )

        return OpenWorldResourceCatalog(
            resources=tuple(
                sorted(
                    resources,
                    key=lambda item: (
                        item.resource_type.casefold(),
                        item.capability_name.casefold(),
                        item.provider_id.casefold(),
                    ),
                )
            )
        )

    def _declared_fields(
        self,
        metadata: Mapping[str, Any],
    ) -> tuple[
        DiscoveredField,
        ...
    ]:
        """Use any structural schema already exposed by a capability.

        canonical_facts are accepted as hints, not as the hard information boundary.
        """

        fields = []

        schema = metadata.get(
            "resource_schema"
        )

        if isinstance(
            schema,
            Mapping,
        ):
            fields.extend(
                flatten_schema_fields(
                    schema
                )
            )

        field_paths = _csv(
            metadata.get(
                "field_paths",
                "",
            )
        )

        for path in field_paths:
            fields.append(
                DiscoveredField(
                    name=(
                        path.rsplit(
                            ".",
                            1,
                        )[-1]
                    ),
                    path=path,
                )
            )

        canonical = _csv(
            metadata.get(
                "canonical_facts",
                "",
            )
        )

        for fact in canonical:
            fields.append(
                DiscoveredField(
                    name=fact,
                    path=fact,
                    description=(
                        "known semantic hint"
                    ),
                )
            )

        descriptions = metadata.get("field_descriptions", {})
        if not isinstance(descriptions, Mapping):
            descriptions = {}

        unique = {}

        for field in fields:
            if field.path in unique:
                continue
            description = str(descriptions.get(field.path) or field.description or "").strip() or None
            unique[field.path] = DiscoveredField(
                name=field.name,
                path=field.path,
                value_type=field.value_type,
                description=description,
            )

        return tuple(
            unique.values()
        )
