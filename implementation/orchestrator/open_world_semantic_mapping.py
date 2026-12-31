"""Model-assisted semantic mapping over dynamically discovered governed schemas."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Protocol

from .open_world_schema import (
    OpenWorldResourceCatalog,
    SEARCH_FIELDS,
)


class StructuredOpenWorldClient(
    Protocol
):
    def complete(
        self,
        *,
        system: str,
        user: str,
        schema: Mapping[str, Any],
        max_output_tokens: int,
    ):
        ...


@dataclass(frozen=True, slots=True)
class SemanticFieldBinding:
    resource_handle: str
    field_path: str
    semantic_role: str


@dataclass(frozen=True, slots=True)
class OpenWorldSemanticResolution:
    information_request: bool
    bindings: tuple[
        SemanticFieldBinding,
        ...
    ]
    candidate_resources: tuple[str, ...] = ()
    request_kind: str = "other"


@dataclass(frozen=True, slots=True)
class OpenWorldSemanticMapper:
    client: StructuredOpenWorldClient
    # The local Teams flow uses only nominations. Send field schemas later,
    # after discovery and grounding, to the existing relational planner.
    nominations_only: bool = False

    def _nominate(self, human_text, catalog):
        import json

        offers = {
            f"{item.resource_type}.{item.operation}.{index}": item.resource_handle
            for index, item in enumerate(catalog.resources)
        }
        # Only the already-approved scalar searches can serve a plain lookup.
        searches = {
            label: [key for key in item.selector_keys if key in SEARCH_FIELDS[item.capability_name]]
            for label, item in zip(offers, catalog.resources)
            if item.capability_name in SEARCH_FIELDS
        }
        collections = [label for label, item in zip(offers, catalog.resources)
                       if item.collection_supported]
        countable = [label for label, item in zip(offers, catalog.resources)
                     if item.collection_supported and item.count_collection_key and item.count_identity_fields]
        schema = {
            "type": "object", "additionalProperties": False,
            "required": ["information_request", "candidate_resources", "request_kind"],
            "properties": {
                "information_request": {"type": "boolean"},
                "candidate_resources": {
                    "type": "array", "maxItems": 4,
                    "items": {"type": "string", "enum": list(offers)},
                },
                "request_kind": {"type": "string", "enum": ["lookup_table", "whole_collection", "collection_count", "other"]},
            },
        }
        answer = self.client.complete(
            system=(
                "Choose the most specific relevant resources for a governed operational query. "
                "The supplied resource labels contain type, operation and index. Prefer search "
                "for a name or a collection and read for one known ID. Use only supplied labels. "
                "Return the minimum sources required. Set information_request to true for "
                "operational data even when there is no match. For ordinary chat set it false "
                "and select none. Select nothing when unsure. Do not answer the question. "
                "For one named record, choose the matching label from scalar_searches. "
                "Only use lookup_table for direct fields selected by one listed search key. "
                "Use whole_collection only for explicit unfiltered lists from collections. "
                "Use collection_count only for the total number of records of one countable_collections label, "
                "without named records, identifiers, conditions, comparisons or other sources. "
                "Provider and resource type names are not record filters. "
                "Use other for filtered counts, calculations, additional conditions, multiple sources, "
                "sorting, rankings, comparisons, ordinary chat and uncertainty."
            ),
            user=json.dumps({"resources": {"resources": list(offers)}, "scalar_searches": searches,
                             "collections": collections, "countable_collections": countable, "question": human_text},
                            separators=(",", ":")),
            schema=schema, max_output_tokens=160,
        )
        if answer["request_kind"] == "lookup_table" and any(
            not searches.get(label) for label in answer["candidate_resources"]
        ):
            raise ValueError("unsupported scalar search")
        allowed_collections = countable if answer["request_kind"] == "collection_count" else collections
        if answer["request_kind"] in {"whole_collection", "collection_count"} and any(
            label not in allowed_collections for label in answer["candidate_resources"]
        ):
            raise ValueError("unsupported collection")
        # Resolve only this catalog's labels. The usual handle, count and
        # non-information checks below still apply to the resolved result.
        return {
            "information_request": answer["information_request"],
            "request_kind": answer["request_kind"],
            "candidate_resources": [offers[label] for label in answer["candidate_resources"]],
        }

    def map(
        self,
        *,
        human_text: str,
        catalog: OpenWorldResourceCatalog,
    ) -> OpenWorldSemanticResolution:
        import json

        if self.nominations_only and catalog.resources:
            result = self._nominate(human_text, catalog)
        else:
            result = self.client.complete(
                system=_SYSTEM,
                user=json.dumps(
                    {
                        "question": human_text,
                        "resources": (
                            catalog.model_context()
                        ),
                    },
                    ensure_ascii=False,
                    separators=(",", ":"),
                ),
                schema=_SCHEMA,
                max_output_tokens=1600,
            )

        if not isinstance(
            result,
            Mapping,
        ):
            raise ValueError(
                "open-world semantic response "
                "must be an object"
            )

        information_request = result.get("information_request")
        if not isinstance(information_request, bool):
            raise ValueError("open-world information classification must be boolean")

        raw_bindings = result.get(
            "bindings",
            []
        )

        bindings = tuple(
            SemanticFieldBinding(
                resource_handle=str(
                    item["resource_handle"]
                ),
                field_path=str(
                    item["field_path"]
                ),
                semantic_role=str(
                    item["semantic_role"]
                ),
            )
            for item in raw_bindings
        )

        candidates = result.get("candidate_resources", [])
        if not isinstance(candidates, list) or any(not isinstance(item, str) for item in candidates):
            raise ValueError("open-world resource candidates must be a list of handles")
        candidates = tuple(dict.fromkeys(item.strip() for item in candidates if item.strip()))
        known_handles = {item.resource_handle for item in catalog.resources}
        if len(candidates) > 4 or not set(candidates).issubset(known_handles):
            raise ValueError("open-world resource candidates are invalid or exceed the probe bound")

        allowed = {
            (
                resource.resource_handle,
                field.path,
            )
            for resource in catalog.resources
            for field in resource.fields
        }

        bindings = tuple(
            binding
            for binding in bindings
            if (
                binding.resource_handle,
                binding.field_path,
            ) in allowed
        )

        if (
            not information_request
            and (bindings or candidates)
        ):
            raise ValueError(
                "non-information resolution cannot "
                "contain field bindings"
            )

        return OpenWorldSemanticResolution(
            information_request=(
                information_request
            ),
            bindings=bindings,
            candidate_resources=candidates,
            request_kind=result.get("request_kind", "other") if self.nominations_only else "other",
        )


_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "information_request",
        "bindings",
        "candidate_resources",
    ],
    "properties": {
        "information_request": {
            "type": "boolean",
        },
        "bindings": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "resource_handle",
                    "field_path",
                    "semantic_role",
                ],
                "properties": {
                    "resource_handle": {
                        "type": "string",
                    },
                    "field_path": {
                        "type": "string",
                    },
                    "semantic_role": {
                        "type": "string",
                    },
                },
            },
        },
        "candidate_resources": {
            "type": "array",
            "maxItems": 4,
            "items": {"type": "string"},
        },
    },
}


_SYSTEM = """
You are Jason's open-world semantic schema mapper.

Determine whether the human is requesting operational information.

IMPORTANT:
- Classify the request independently of whether the currently supplied schemas
  already expose a matching field.
- If the human asks for facts, state, inventory, measurements, configuration,
  status, history, relationships, counts, rankings, comparisons, or other
  operational data about managed resources, information_request must be true.
- An empty or incomplete field match does NOT make an operational information
  request into ordinary conversation.
- bindings may be empty when the current catalog does not yet expose a usable
  field; later governed structural discovery may expand the catalog.
- For an information request, candidate_resources may name up to four relevant
  resource handles for bounded structural discovery, even when no field matches.
  Use only supplied handles; return an empty list if relevance is unclear.

For operational information:
- inspect the supplied live resource schemas;
- map concepts in the question to fields actually exposed by those schemas;
- identify resources only by their opaque resource_handle;
- do not infer or name providers, vendors, connectors, APIs, or capabilities;
- do not answer the question;
- do not invent values, fields, resources, or relationships.

Known semantic hints may help but are never required for a discovered field to
be usable.

For ordinary non-operational conversation:
- information_request must be false;
- bindings must be empty.
- candidate_resources must be empty.

Return only the structured object required by the schema.
""".strip()
