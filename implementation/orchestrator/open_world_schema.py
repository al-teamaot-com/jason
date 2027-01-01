"""Provider-neutral open-world resource schema discovery.

This layer describes what governed resources currently expose without requiring
Jason developers to predeclare every possible semantic fact.

It does not execute providers directly and does not grant authority.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re
from typing import Any, Iterable, Mapping, Sequence

from .provider_read_capability_catalog import SERVICE_SERVICE_BUNDLE_SEARCH
from .resource_capability_catalog import MANAGEMENT_SITE_SEARCH


class OpenWorldSchemaError(RuntimeError):
    pass


# Only scalar search fields are eligible. Pagination and raw filter controls
# are never forwarded from the conversation binder.
SEARCH_FIELDS = {
    MANAGEMENT_SITE_SEARCH: ("name", "site", "site_id"),
    SERVICE_SERVICE_BUNDLE_SEARCH: ("name", "resource_id"),
}


@dataclass(frozen=True, slots=True)
class GroundedSearchFilter:
    key: str
    value: str


SelectorReference = str | GroundedSearchFilter


def selector_arguments(
    capability: str, keys: tuple[str, ...], reference: SelectorReference | None,
) -> dict[str, str]:
    """Use the same grounded argument for schema sampling and execution."""
    if reference is None:
        return {}
    if isinstance(reference, GroundedSearchFilter):
        if (reference.key not in keys or reference.key not in SEARCH_FIELDS.get(capability, ())
                or not isinstance(reference.value, str) or not reference.value.strip()):
            raise OpenWorldSchemaError("invalid grounded search filter")
        return {reference.key: reference.value}
    if capability in SEARCH_FIELDS or not isinstance(reference, str):
        raise OpenWorldSchemaError("search filter requires a grounded field")
    return {"selector": reference.strip()} if reference.strip() else {}


@dataclass(frozen=True, slots=True)
class DiscoveredField:
    name: str
    path: str
    value_type: str | None = None
    description: str | None = None

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError(
                "discovered field name is required"
            )
        if not self.path.strip():
            raise ValueError(
                "discovered field path is required"
            )


@dataclass(frozen=True, slots=True)
class DiscoveredResourceSchema:
    provider_id: str
    capability_name: str
    resource_type: str
    operation: str
    collection_supported: bool
    selector_keys: tuple[str, ...]
    fields: tuple[DiscoveredField, ...]
    selector_source_policy: tuple[
        tuple[str, str],
        ...
    ] = ()
    query_filter_bindings: tuple[
        tuple[str, str, str],
        ...
    ] = ()

    collection_aliases: tuple[str, ...] = ()
    named_lookup_aliases: tuple[str, ...] = ()
    count_collection_key: str = ""
    count_identity_fields: tuple[str, ...] = ()

    @property
    def resource_handle(self) -> str:
        raw = "|".join(
            (
                self.provider_id,
                self.capability_name,
                self.resource_type,
                self.operation,
            )
        ).encode("utf-8")

        return (
            "resource_"
            + hashlib.sha256(
                raw
            ).hexdigest()[:20]
        )

    def __post_init__(self) -> None:
        if not self.provider_id.strip():
            raise ValueError(
                "provider_id is required"
            )
        if not self.capability_name.strip():
            raise ValueError(
                "capability_name is required"
            )
        if not self.resource_type.strip():
            raise ValueError(
                "resource_type is required"
            )
        if self.operation not in {
            "read",
            "search",
        }:
            raise ValueError(
                "unsupported discovered operation"
            )


def explicit_named_lookup(text: str, resource: DiscoveredResourceSchema) -> str | None:
    return explicit_named_literal(text, provider_id=resource.provider_id, aliases=resource.named_lookup_aliases)


def named_lookup_tail(text: str, *, provider_id: str, aliases: tuple[str, ...]) -> str | None:
    """Recognize the exact registered named-resource prefix, including ambiguous tails."""
    if not aliases:
        return None
    # Ignore terminal sentence punctuation, never punctuation inside a quoted name.
    text = text.strip()
    if text[-1:] in ("?", ".", "!"):
        text = text[:-1].rstrip()
    provider = " ".join(provider_id.replace("_", " ").split())
    aliases = sorted({alias.strip() for alias in aliases if alias.strip()},
                     key=lambda item: (-len(item), item.casefold()))
    if not aliases:
        return None
    target = rf"(?:{re.escape(provider)} )?(?:{'|'.join(map(re.escape, aliases))})"
    match = re.fullmatch(
        rf"(?:(?:find|show|locate|look up) (?:the )?{target}(?: (?:named|called))? |"
        rf"which {target} (?:is named|is called) )(.+)", text, re.IGNORECASE,
    )
    if match is None:
        return None
    return match.group(1)


def explicit_named_literal(text: str, *, provider_id: str, aliases: tuple[str, ...]) -> str | None:
    """Return one verbatim named-record selector only for a complete, plain lookup."""
    literal = named_lookup_tail(text, provider_id=provider_id, aliases=aliases)
    if literal is None:
        return None
    if len(literal) >= 2 and literal[0] in ("'", '"') and literal[-1] == literal[0]:
        # A quoted value can legitimately contain words or punctuation otherwise
        # ambiguous with a condition. Reject interior quote/control characters.
        quoted = literal[0]
        literal = literal[1:-1]
        if quoted in literal:
            return None
    else:
        if not re.fullmatch(r"[\w][\w .'-]*", literal):
            return None
        if re.search(r"\b(?:and|or|with|where|whose|which|that|except|including|only|count|"
                     r"compare|after|before|over|under|all|any|every|each|for|from|in|on|at|by|has|have|is|are|not|without|"
                     r"near|between|when|during|plus|versus|vs|excluding|exclude|greater|less|equals|equal|matching|containing|contains|starts|ends)\b", literal, re.IGNORECASE):
            return None
        if literal.casefold() in {"it", "them", "this", "that", "those", "these", "none",
                                  "named", "called", "name", "id", "uid", "details", "prices",
                                  "price", "information", "status", "records", "record"} or literal.isdecimal():
            return None
    if not literal or literal != literal.strip() or len(literal) > 128 or not literal.isprintable():
        return None
    return literal


def explicit_collection_request(text: str, resource: DiscoveredResourceSchema, *, count: bool) -> bool:
    """A full-turn, registry-grounded admission proof; no model omission can widen it."""
    if not resource.collection_supported or not resource.collection_aliases:
        return False
    text = " ".join(text.casefold().split()).rstrip("?.!")
    provider = " ".join(resource.provider_id.casefold().replace("_", " ").split())
    aliases = tuple(" ".join(alias.casefold().split()) for alias in resource.collection_aliases)
    names = "(?:" + "|".join(re.escape(alias) for alias in aliases if alias) + ")"
    target = rf"(?:{re.escape(provider)} )?{names}"
    if count:
        if not resource.count_collection_key or not resource.count_identity_fields:
            return False
        return re.fullmatch(
            rf"(?:how many {target}(?: are there| do we have| exist)?|"
            rf"count (?:all )?{target}|(?:what is|what's) the (?:total )?number of {target})", text,
        ) is not None
    # Explicit unfiltered whole-list wording; direct field projections must
    # be composed solely of registered field labels, never a predicate.
    if re.fullmatch(rf"(?:show|list|display|get) (?:all |the )?{target}", text):
        return True
    fields = set()
    for field in resource.fields:
        name = field.name.casefold()
        if re.fullmatch(r"[a-z][a-z0-9_]*", name):
            fields.update((name, name + "s"))
    if not fields:
        return False
    field_pattern = "(?:" + "|".join(map(re.escape, sorted(fields))) + ")"
    return re.fullmatch(
        rf"(?:show|list|display) {field_pattern}(?:(?:, ?| and ){field_pattern})* of all {target}", text,
    ) is not None


@dataclass(frozen=True, slots=True)
class OpenWorldResourceCatalog:
    resources: tuple[
        DiscoveredResourceSchema,
        ...
    ]

    def model_context(self) -> Mapping[str, Any]:
        return {
            "resources": [
                {
                    "resource_handle": (
                        item.resource_handle
                    ),
                    "resource_type": item.resource_type,
                    "operation": item.operation,
                    "collection_supported": (
                        item.collection_supported
                    ),
                    "selector_keys": list(
                        item.selector_keys
                    ),
                    "selector_source_policy": {
                        key: policy
                        for key, policy
                        in item.selector_source_policy
                    },
                    "lookup_fields": sorted({
                        field for field, operator, _ in item.query_filter_bindings
                        if operator == "eq"
                    }),
                    "fields": [
                        {
                            "name": field.name,
                            "path": field.path,
                            "value_type": (
                                field.value_type
                            ),
                            "description": (
                                field.description
                            ),
                        }
                        for field in item.fields
                    ],
                }
                for item in self.resources
            ]
        }


def flatten_schema_fields(
    value: Any,
    *,
    prefix: str = "",
    max_depth: int = 8,
    max_fields: int = 1000,
) -> tuple[DiscoveredField, ...]:
    """Flatten structural schema/sample data into provider-neutral field paths.

    This is generic structural discovery. It contains no domain field names.
    """

    output: list[
        DiscoveredField
    ] = []

    def add(
        name: str,
        path: str,
        value_type: str | None,
    ) -> None:
        if len(output) >= max_fields:
            return

        output.append(
            DiscoveredField(
                name=name,
                path=path,
                value_type=value_type,
            )
        )

    def walk(
        item: Any,
        path: str,
        depth: int,
    ) -> None:
        if depth > max_depth:
            return

        if isinstance(
            item,
            Mapping,
        ):
            for key, child in item.items():
                key = str(key)
                child_path = (
                    f"{path}.{key}"
                    if path
                    else key
                )

                if isinstance(
                    child,
                    Mapping,
                ):
                    walk(
                        child,
                        child_path,
                        depth + 1,
                    )
                elif isinstance(
                    child,
                    Sequence,
                ) and not isinstance(
                    child,
                    (str, bytes, bytearray),
                ):
                    add(
                        key,
                        child_path,
                        "array",
                    )

                    for sample in child[:1]:
                        walk(
                            sample,
                            child_path + "[]",
                            depth + 1,
                        )
                else:
                    add(
                        key,
                        child_path,
                        infer_value_type(
                            child
                        ),
                    )

            return

        if isinstance(
            item,
            Sequence,
        ) and not isinstance(
            item,
            (str, bytes, bytearray),
        ):
            for sample in item[:1]:
                walk(
                    sample,
                    path + "[]",
                    depth + 1,
                )

    walk(
        value,
        prefix,
        0,
    )

    unique = {}

    for field in output:
        unique.setdefault(
            field.path,
            field,
        )

    return tuple(
        unique.values()
    )


def infer_value_type(
    value: Any,
) -> str | None:
    if value is None:
        return None
    if isinstance(
        value,
        bool,
    ):
        return "boolean"
    if isinstance(
        value,
        int,
    ) and not isinstance(
        value,
        bool,
    ):
        return "integer"
    if isinstance(
        value,
        float,
    ):
        return "number"
    if isinstance(
        value,
        str,
    ):
        return "string"
    if isinstance(
        value,
        Mapping,
    ):
        return "object"
    if isinstance(
        value,
        Sequence,
    ) and not isinstance(
        value,
        (str, bytes, bytearray),
    ):
        return "array"
    return None
