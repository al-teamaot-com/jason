"""Compile arbitrary human information questions over discovered field paths.

The planner operates on opaque resources and structural field paths. It does not
depend on canonical fact vocabulary, provider names, or question templates.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import json
from typing import Any, Mapping, Protocol

from .governed_query import (
    GovernedQueryPlan,
    QueryAggregate,
    QueryArithmetic,
    QueryField,
    QueryJoin,
    QueryLiteral,
    QueryOrder,
    QueryOutput,
    QueryPredicate,
    QueryProjection,
    QueryRelativeTime,
)
from .open_world_schema import (
    OpenWorldResourceCatalog,
    SelectorReference,
)


class OpenWorldQueryPlanningError(
    RuntimeError
):
    pass


class StructuredOpenWorldPlanningClient(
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
class OpenWorldQuerySource:
    alias: str
    resource_handle: str
    field_paths: tuple[str, ...]
    selector_reference: SelectorReference | None = None
    collection_only: bool = False


@dataclass(frozen=True, slots=True)
class OpenWorldLookupField:
    name: str
    field_path: str


@dataclass(frozen=True, slots=True)
class OpenWorldLookup:
    alias: str
    resource_handle: str
    input_output: str
    match_field: str
    fields: tuple[OpenWorldLookupField, ...]


@dataclass(frozen=True, slots=True)
class OpenWorldQueryPlan:
    sources: tuple[
        OpenWorldQuerySource,
        ...
    ]
    relational_plan: GovernedQueryPlan
    answer_mode: str
    lookups: tuple[OpenWorldLookup, ...] = ()


@dataclass(frozen=True, slots=True)
class OpenWorldQueryPlanner:
    client: StructuredOpenWorldPlanningClient

    def _columns(self, human_text, catalog):
        """Let one local source request plain columns without generating a whole expression tree."""
        item, = catalog.resources
        paths = list(dict.fromkeys(field.path for field in item.fields if field.path.strip()))
        if not paths:
            raise OpenWorldQueryPlanningError("no queryable columns")
        result = self.client.complete(
            system=(
                "Choose the requested columns for a simple table from this one source. "
                "Resource selection is already handled. Use exact field paths, only as requested. "
                "Return an empty list for any further filtering, calculation, comparison, "
                "ordering, aggregation, limits, relationships, or uncertainty."
            ),
            user=json.dumps({"question": human_text, "resources": catalog.model_context()},
                            ensure_ascii=False, separators=(",", ":")),
            schema={
                "type": "object", "additionalProperties": False, "required": ["field_paths"],
                "properties": {"field_paths": {
                    "type": "array", "maxItems": min(16, len(paths)),
                    "items": {"type": "string", "enum": paths},
                }},
            },
            max_output_tokens=256,
        )
        fields = list(dict.fromkeys(result["field_paths"]))
        if not fields:
            return None
        return {
            "sources": [{"alias": "rows", "resource_handle": item.resource_handle, "field_paths": fields}],
            "projections": [
                {"name": path, "expression": {"kind": "field", "source": "rows", "field_path": path}}
                for path in fields
            ],
            "answer_mode": "table",
        }

    def named_lookup(self, *, catalog: OpenWorldResourceCatalog) -> OpenWorldQueryPlan:
        """Plain named search: project the already registered display name only."""
        if len(catalog.resources) != 1 or "name" not in {f.path for f in catalog.resources[0].fields}:
            raise OpenWorldQueryPlanningError("named lookup requires one declared name resource")
        resource = catalog.resources[0]
        proposal = {
            "sources": [{"alias": "rows", "resource_handle": resource.resource_handle, "field_paths": ["name"]}],
            "projections": [{"name": "name", "expression": {"kind": "field", "source": "rows", "field_path": "name"}}],
            "answer_mode": "table",
        }
        lowered = _minimize_query_sources(_lower(proposal=proposal, catalog=catalog))
        _validate_relational_topology(lowered)
        return lowered

    def collection_count(self, *, catalog: OpenWorldResourceCatalog) -> OpenWorldQueryPlan:
        """Reuse the governed scalar aggregator for one authorized unfiltered collection."""
        if len(catalog.resources) != 1 or not catalog.resources[0].collection_supported:
            raise OpenWorldQueryPlanningError("count requires one governed collection")
        resource = catalog.resources[0]
        fields = resource.count_identity_fields
        if not resource.count_collection_key or not fields:
            raise OpenWorldQueryPlanningError("no declared record fields for count")
        return OpenWorldQueryPlan(
            sources=(OpenWorldQuerySource("rows", resource.resource_handle, fields, collection_only=True),),
            relational_plan=GovernedQueryPlan(
                sources=("rows",), aggregates=(QueryAggregate("count", "count"),),
            ),
            answer_mode="scalar",
        )

    def plan(
        self,
        *,
        human_text: str,
        catalog: OpenWorldResourceCatalog,
        compact_columns: bool = False,
    ) -> OpenWorldQueryPlan:
        resources = (
            catalog.model_context()
        )

        if compact_columns and len(catalog.resources) == 1:
            proposal = self._columns(human_text, catalog)
            if proposal is not None:
                lowered = _minimize_query_sources(_lower(proposal=proposal, catalog=catalog))
                _validate_relational_topology(lowered)
                return lowered

        previous_proposal = None
        validation_error = None

        for attempt in range(2):
            user_payload = {
                "question": human_text,
                "resources": resources,
            }

            system = _SYSTEM

            if attempt > 0:
                user_payload[
                    "previous_proposal"
                ] = previous_proposal

                user_payload[
                    "validation_error"
                ] = validation_error

                user_payload[
                    "declared_source_aliases"
                ] = _proposal_aliases(
                    previous_proposal
                )

                system = (
                    _SYSTEM
                    + "\n\n"
                    + _REPAIR
                )

            proposal = self.client.complete(
                system=system,
                user=json.dumps(
                    user_payload,
                    ensure_ascii=False,
                    separators=(",", ":"),
                ),
                schema=_schema(catalog),
                max_output_tokens=2400,
            )

            try:
                if not isinstance(
                    proposal,
                    Mapping,
                ):
                    raise OpenWorldQueryPlanningError(
                        "open-world query proposal "
                        "must be an object"
                    )

                lowered = _lower(
                    proposal=proposal,
                    catalog=catalog,
                )

                lowered = _minimize_query_sources(
                    lowered
                )

                _validate_relational_topology(
                    lowered
                )

                return lowered

            except OpenWorldQueryPlanningError as error:
                previous_proposal = proposal
                validation_error = str(
                    error
                )

                if attempt == 1:
                    raise

        raise OpenWorldQueryPlanningError(
            "open-world query planning exhausted "
            "its bounded repair attempts"
        )


def _proposal_aliases(
    proposal: Mapping[str, Any] | None,
) -> tuple[str, ...]:
    if not isinstance(
        proposal,
        Mapping,
    ):
        return ()

    sources = proposal.get(
        "sources",
        (),
    )

    if not isinstance(
        sources,
        list,
    ):
        return ()

    return tuple(
        dict.fromkeys(
            str(
                item.get(
                    "alias",
                    "",
                )
            ).strip()
            for item in sources
            if (
                isinstance(
                    item,
                    Mapping,
                )
                and str(
                    item.get(
                        "alias",
                        "",
                    )
                ).strip()
            )
        )
    )


def _minimize_query_sources(
    plan: OpenWorldQueryPlan,
) -> OpenWorldQueryPlan:
    """Remove model-selected sources that cannot affect the relational result.

    Source selection is advisory model output. A source becomes semantically
    necessary only when the lowered deterministic query references its alias.
    Removing a completely unreferenced source cannot change the query result
    and prevents unnecessary governed reads.

    Sources participating in joins are always retained. If multiple actually
    used sources remain, normal explicit-join validation still applies.
    """

    if len(plan.sources) <= 1:
        return plan

    used_aliases = set()

    relational = plan.relational_plan

    def observe_expression(expression):
        if expression is None:
            return

        source = getattr(
            expression,
            "source",
            None,
        )

        if source:
            used_aliases.add(
                str(source)
            )
        if isinstance(expression, QueryArithmetic):
            observe_expression(expression.left)
            observe_expression(expression.right)

    for join in relational.joins:
        left_source = getattr(
            join,
            "left_source",
            None,
        )
        right_source = getattr(
            join,
            "right_source",
            None,
        )

        if left_source:
            used_aliases.add(
                str(left_source)
            )

        if right_source:
            used_aliases.add(
                str(right_source)
            )

        observe_expression(
            getattr(
                join,
                "left",
                None,
            )
        )
        observe_expression(
            getattr(
                join,
                "right",
                None,
            )
        )

    for predicate in relational.filters:
        observe_expression(
            getattr(
                predicate,
                "left",
                None,
            )
        )
        observe_expression(
            getattr(
                predicate,
                "right",
                None,
            )
        )

    for projection in relational.projections:
        observe_expression(
            getattr(
                projection,
                "expression",
                None,
            )
        )

    for grouping in relational.group_by:
        observe_expression(
            getattr(
                grouping,
                "expression",
                grouping,
            )
        )

    for aggregate in relational.aggregates:
        observe_expression(
            getattr(
                aggregate,
                "expression",
                None,
            )
        )

    for ordering in relational.order_by:
        observe_expression(
            getattr(
                ordering,
                "expression",
                None,
            )
        )

    if not used_aliases:
        # A scalar count-style query can legitimately carry no field expression.
        # In that situation preserve exactly one deterministic source rather than
        # allowing model over-selection to create meaningless multi-source reads.
        retained_sources = (
            plan.sources[0],
        )

        retained_aliases = tuple(
            source.alias
            for source in retained_sources
        )

        return replace(
            plan,
            sources=retained_sources,
            relational_plan=replace(
                plan.relational_plan,
                sources=retained_aliases,
            ),
        )

    retained = tuple(
        source
        for source in plan.sources
        if source.alias in used_aliases
    )

    if not retained:
        raise OpenWorldQueryPlanningError(
            "query expressions reference no "
            "selected governed source"
        )

    retained_aliases = tuple(
        source.alias
        for source in retained
    )

    return replace(
        plan,
        sources=retained,
        relational_plan=replace(
            plan.relational_plan,
            sources=retained_aliases,
        ),
    )


def _validate_relational_topology(
    plan: OpenWorldQueryPlan,
) -> None:
    """Validate generic relational invariants before governed execution.

    The deterministic query engine remains authoritative and performs its
    own validation again. This earlier boundary exists so invalid model
    proposals can use the bounded planner-repair path instead of failing
    only after governed provider reads have already occurred.
    """

    source_count = len(
        plan.sources
    )

    joins = tuple(
        plan.relational_plan.joins
    )

    if (
        source_count > 1
        and not joins
    ):
        raise OpenWorldQueryPlanningError(
            "multiple query sources require "
            "explicit governed joins; "
            "remove unnecessary sources or "
            "provide explicit field-to-field joins"
        )


def _lower(
    *,
    proposal: Mapping[str, Any],
    catalog: OpenWorldResourceCatalog,
) -> OpenWorldQueryPlan:
    known = {
        resource.resource_handle: resource
        for resource in catalog.resources
    }

    source_items = proposal.get(
        "sources",
        []
    )

    if not source_items:
        raise OpenWorldQueryPlanningError(
            "open-world query requires at least one source"
        )

    sources = []
    aliases = set()
    allowed_fields = {}

    for item in source_items:
        alias = str(
            item["alias"]
        ).strip()

        handle = str(
            item["resource_handle"]
        ).strip()

        if not alias or alias in aliases:
            raise OpenWorldQueryPlanningError(
                "source aliases must be unique and non-empty"
            )

        resource = known.get(
            handle
        )

        if resource is None:
            raise OpenWorldQueryPlanningError(
                "query selected an unknown resource handle"
            )

        selected = tuple(
            str(path)
            for path in item[
                "field_paths"
            ]
        )

        available = {
            field.path
            for field in resource.fields
        }

        if not selected:
            raise OpenWorldQueryPlanningError(
                "query source selected no fields "
                f"for resource_handle={handle}"
            )

        invalid_fields = tuple(
            path
            for path in selected
            if path not in available
        )

        if invalid_fields:
            raise OpenWorldQueryPlanningError(
                "query selected field paths outside "
                "the discovered governed schema: "
                f"resource_handle={handle}; "
                f"invalid_field_paths={invalid_fields}"
            )

        aliases.add(
            alias
        )

        allowed_fields[
            alias
        ] = set(
            selected
        )

        proposed_selector = (
            item.get(
                "selector_reference"
            )
        )

        if proposed_selector not in (
            None,
            "",
        ):
            raise OpenWorldQueryPlanningError(
                "query planner cannot supply "
                "resource selectors"
            )

        sources.append(
            OpenWorldQuerySource(
                alias=alias,
                resource_handle=handle,
                field_paths=selected,
                selector_reference=None,
            )
        )

    def expression(
        raw,
    ):
        kind = raw["kind"]

        if kind == "field":
            alias = raw["source"]
            field = raw["field_path"]

            if alias not in allowed_fields:
                raise OpenWorldQueryPlanningError(
                    "expression references an unknown "
                    "query-local source alias: "
                    f"source={alias}; "
                    "declared_source_aliases="
                    f"{tuple(sorted(allowed_fields))}"
                )

            if (
                field
                not in allowed_fields[
                    alias
                ]
            ):
                raise OpenWorldQueryPlanningError(
                    "expression references a field "
                    "outside selected source schema: "
                    f"source={alias}; "
                    f"invalid_field_path={field}"
                )

            return QueryField(
                source=alias,
                fact=field,
            )

        if kind == "literal":
            return QueryLiteral(
                value=raw.get(
                    "value"
                )
            )

        if kind == "relative_time":
            return QueryRelativeTime(
                amount=int(
                    raw["amount"]
                ),
                unit=raw["unit"],
                direction=raw[
                    "direction"
                ],
            )

        if kind == "output":
            return QueryOutput(
                name=raw[
                    "output"
                ]
            )

        if kind == "arithmetic":
            left = raw.get("left")
            right = raw.get("right")
            operator = str(raw.get("operator") or "").strip()
            if not isinstance(left, Mapping) or not isinstance(right, Mapping):
                raise OpenWorldQueryPlanningError("arithmetic expression requires two operands")
            return QueryArithmetic(
                left=expression(left),
                operator=operator,
                right=expression(right),
            )

        raise OpenWorldQueryPlanningError(
            "unsupported expression kind"
        )

    joins = tuple(
        QueryJoin(
            left=expression(
                item["left"]
            ),
            right=expression(
                item["right"]
            ),
            join_type=item["kind"],
        )
        for item in proposal.get(
            "joins",
            []
        )
    )

    filters = tuple(
        QueryPredicate(
            left=expression(
                item["left"]
            ),
            operator=item[
                "operator"
            ],
            right=expression(
                item["right"]
            ),
        )
        for item in proposal.get(
            "filters",
            []
        )
    )

    projections = tuple(
        QueryProjection(
            name=item["name"],
            expression=expression(
                item["expression"]
            ),
        )
        for item in proposal.get(
            "projections",
            []
        )
    )

    groups = tuple(
        QueryProjection(
            name=item["name"],
            expression=expression(
                item["expression"]
            ),
        )
        for item in proposal.get(
            "group_by",
            []
        )
    )

    aggregates = tuple(
        QueryAggregate(
            name=item["name"],
            operation=item[
                "function"
            ],
            expression=(
                None
                if item[
                    "expression"
                ] is None
                else expression(
                    item[
                        "expression"
                    ]
                )
            ),
        )
        for item in proposal.get(
            "aggregates",
            []
        )
    )

    orders = tuple(
        QueryOrder(
            expression=expression(
                item["expression"]
            ),
            direction=item[
                "direction"
            ],
        )
        for item in proposal.get(
            "order_by",
            []
        )
    )

    relational = GovernedQueryPlan(
        sources=tuple(
            source.alias
            for source in sources
        ),
        joins=joins,
        filters=filters,
        projections=projections,
        group_by=groups,
        aggregates=aggregates,
        order_by=orders,
        limit=proposal.get(
            "limit"
        ),
    )

    available_outputs = {
        item.name for item in projections
    } | {item.name for item in groups} | {item.name for item in aggregates}
    lookup_aliases = set()
    lookups = []
    for item in proposal.get("lookups", []):
        alias = str(item["alias"]).strip()
        handle = str(item["resource_handle"]).strip()
        input_output = str(item["input_output"]).strip()
        match_field = str(item["match_field"]).strip()
        resource = known.get(handle)
        if not alias or alias in lookup_aliases:
            raise OpenWorldQueryPlanningError("lookup aliases must be unique and non-empty")
        if resource is None or not resource.collection_supported:
            raise OpenWorldQueryPlanningError("lookup requires a governed collection resource")
        safe_lookup_fields = {
            field for field, operator, _ in resource.query_filter_bindings
            if operator == "eq"
        }
        if match_field not in safe_lookup_fields:
            raise OpenWorldQueryPlanningError("lookup match field is not declared lookup-safe")
        if input_output not in available_outputs:
            raise OpenWorldQueryPlanningError("lookup input must reference an existing query/lookup output")
        fields = []
        resource_fields = {field.path for field in resource.fields}
        for raw_field in item["fields"]:
            name = str(raw_field["name"]).strip()
            field_path = str(raw_field["field_path"]).strip()
            if not name or name in available_outputs:
                raise OpenWorldQueryPlanningError("lookup output names must be unique")
            if field_path not in resource_fields:
                raise OpenWorldQueryPlanningError("lookup selected field outside discovered schema")
            fields.append(OpenWorldLookupField(name=name, field_path=field_path))
            available_outputs.add(name)
        if not fields:
            raise OpenWorldQueryPlanningError("lookup requires at least one output field")
        lookup_aliases.add(alias)
        lookups.append(OpenWorldLookup(
            alias=alias, resource_handle=handle, input_output=input_output,
            match_field=match_field, fields=tuple(fields),
        ))
    if len(lookups) > 3:
        raise OpenWorldQueryPlanningError("query exceeds bounded lookup depth")

    return OpenWorldQueryPlan(
        sources=tuple(
            sources
        ),
        relational_plan=relational,
        answer_mode=proposal[
            "answer_mode"
        ],
        lookups=tuple(lookups),
    )


def _expression_schema(
    *,
    field_paths: tuple[str, ...] | None = None,
):
    field_path_schema = {
        "type": [
            "string",
            "null",
        ],
    }

    if field_paths:
        field_path_schema = {
            "anyOf": [
                {
                    "type": "string",
                    "enum": list(
                        field_paths
                    ),
                },
                {
                    "type": "null",
                },
            ],
        }

    operand = {
        "type": "object",
        "additionalProperties": False,
        "required": ["kind", "source", "field_path", "value", "amount", "unit", "direction", "output"],
        "properties": {
            "kind": {"type": "string", "enum": ["field", "literal", "relative_time", "output"]},
            "source": {"type": ["string", "null"]},
            "field_path": field_path_schema,
            "value": {"type": ["string", "number", "boolean", "null"]},
            "amount": {"type": ["integer", "null"]},
            "unit": {"type": ["string", "null"]},
            "direction": {"type": ["string", "null"]},
            "output": {"type": ["string", "null"]},
        },
    }

    return {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "kind",
            "source",
            "field_path",
            "value",
            "amount",
            "unit",
            "direction",
            "output",
            "operator",
            "left",
            "right",
        ],
        "properties": {
            "kind": {
                "type": "string",
                "enum": [
                    "field",
                    "literal",
                    "relative_time",
                    "output",
                    "arithmetic",
                ],
            },
            "source": {
                "type": [
                    "string",
                    "null",
                ],
            },
            "field_path": (
                field_path_schema
            ),
            "value": {
                "type": [
                    "string",
                    "number",
                    "boolean",
                    "null",
                ],
            },
            "amount": {
                "type": [
                    "integer",
                    "null",
                ],
            },
            "unit": {
                "type": [
                    "string",
                    "null",
                ],
            },
            "direction": {
                "type": [
                    "string",
                    "null",
                ],
            },
            "output": {
                "type": [
                    "string",
                    "null",
                ],
            },
            "operator": {
                "type": ["string", "null"],
                "enum": ["add", "subtract", "multiply", "divide", None],
            },
            "left": {"anyOf": [operand, {"type": "null"}]},
            "right": {"anyOf": [operand, {"type": "null"}]},
        },
    }


def _schema(
    catalog: OpenWorldResourceCatalog,
):
    """Build the model contract from current governed catalog truth.

    Resource handles and source field paths are constrained together so the
    language model cannot emit a field that does not belong to its selected
    governed resource. Deterministic lowering still validates the proposal.
    """

    all_fields = tuple(
        dict.fromkeys(
            field.path
            for resource in catalog.resources
            for field in resource.fields
            if field.path.strip()
        )
    )

    if not all_fields:
        raise OpenWorldQueryPlanningError(
            "governed planning catalog exposes "
            "no queryable fields"
        )

    expression = _expression_schema(
        field_paths=all_fields,
    )

    named_expression = {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "name",
            "expression",
        ],
        "properties": {
            "name": {
                "type": "string",
            },
            "expression": expression,
        },
    }

    source_variants = []

    for resource in catalog.resources:
        fields = tuple(
            dict.fromkeys(
                field.path
                for field in resource.fields
                if field.path.strip()
            )
        )

        if not fields:
            continue

        source_variants.append(
            {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "alias",
                    "resource_handle",
                    "field_paths",
                    "selector_reference",
                ],
                "properties": {
                    "alias": {
                        "type": "string",
                    },
                    "resource_handle": {
                        "type": "string",
                        "enum": [
                            resource.resource_handle
                        ],
                    },
                    "field_paths": {
                        "type": "array",
                        "minItems": 1,
                        "items": {
                            "type": "string",
                            "enum": list(
                                fields
                            ),
                        },
                    },
                    "selector_reference": {
                        "type": "null",
                    },
                },
            }
        )

    if not source_variants:
        raise OpenWorldQueryPlanningError(
            "governed planning catalog exposes "
            "no executable query sources"
        )

    lookup_variants = []
    for resource in catalog.resources:
        lookup_fields = sorted({
            field for field, operator, _ in resource.query_filter_bindings
            if operator == "eq"
        })
        fields = tuple(field.path for field in resource.fields if field.path.strip())
        if not resource.collection_supported or not lookup_fields or not fields:
            continue
        lookup_variants.append({
            "type": "object",
            "additionalProperties": False,
            "required": ["alias", "resource_handle", "input_output", "match_field", "fields"],
            "properties": {
                "alias": {"type": "string"},
                "resource_handle": {"type": "string", "enum": [resource.resource_handle]},
                "input_output": {"type": "string"},
                "match_field": {"type": "string", "enum": lookup_fields},
                "fields": {
                    "type": "array", "minItems": 1, "maxItems": 8,
                    "items": {
                        "type": "object", "additionalProperties": False,
                        "required": ["name", "field_path"],
                        "properties": {
                            "name": {"type": "string"},
                            "field_path": {"type": "string", "enum": list(fields)},
                        },
                    },
                },
            },
        })

    return {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "sources",
            "joins",
            "filters",
            "projections",
            "group_by",
            "aggregates",
            "order_by",
            "limit",
            "answer_mode",
            "lookups",
        ],
        "properties": {
            "sources": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "anyOf": (
                        source_variants
                    ),
                },
            },
            "joins": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": [
                        "kind",
                        "left",
                        "right",
                    ],
                    "properties": {
                        "kind": {
                            "type": "string",
                            "enum": [
                                "inner",
                                "left",
                            ],
                        },
                        "left": expression,
                        "right": expression,
                    },
                },
            },
            "filters": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": [
                        "left",
                        "operator",
                        "right",
                    ],
                    "properties": {
                        "left": expression,
                        "operator": {
                            "type": "string",
                            "enum": [
                                "eq",
                                "ne",
                                "gt",
                                "gte",
                                "lt",
                                "lte",
                                "contains",
                                "in",
                            ],
                        },
                        "right": expression,
                    },
                },
            },
            "projections": {
                "type": "array",
                "items": (
                    named_expression
                ),
            },
            "group_by": {
                "type": "array",
                "items": (
                    named_expression
                ),
            },
            "aggregates": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": [
                        "name",
                        "function",
                        "expression",
                    ],
                    "properties": {
                        "name": {
                            "type": "string",
                        },
                        "function": {
                            "type": "string",
                            "enum": [
                                "count",
                                "count_distinct",
                                "sum",
                                "min",
                                "max",
                                "avg",
                            ],
                        },
                        "expression": {
                            "anyOf": [
                                expression,
                                {
                                    "type": "null",
                                },
                            ],
                        },
                    },
                },
            },
            "order_by": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": [
                        "expression",
                        "direction",
                    ],
                    "properties": {
                        "expression": (
                            expression
                        ),
                        "direction": {
                            "type": "string",
                            "enum": [
                                "asc",
                                "desc",
                            ],
                        },
                    },
                },
            },
            "limit": {
                "type": [
                    "integer",
                    "null",
                ],
            },
            "lookups": {
                "type": "array",
                "maxItems": 3,
                "items": ({"anyOf": lookup_variants} if lookup_variants else {"type": "object", "maxProperties": 0}),
            },
            "answer_mode": {
                "type": "string",
                "enum": [
                    "scalar",
                    "boolean",
                    "table",
                    "summary",
                ],
            },
        },
    }


_REPAIR = """
The previous structured query proposal failed deterministic validation.

Repair the proposal using only the supplied live resource catalog.

Rules:
- Preserve the meaning of the human question.
- Treat the validation error as feedback, not as evidence.
- Do not invent resource handles, field paths, or source aliases.
- Use only resource handles and field paths present in the supplied catalog.
- Every field expression source must reference an alias declared in sources.
- If declared_source_aliases is supplied, use it as the query-local alias set
  unless the repaired sources array deliberately changes that set.
- Do not remove a required concept merely to make validation succeed.
- If the requested information cannot be represented by the supplied schema,
  return the closest valid query that preserves the requested meaning without
  inventing data or relationships.
- The repaired proposal will be deterministically validated again.

Return only the repaired structured query object.
""".strip()


_SYSTEM = """
You are Jason's open-world governed query planner.

Translate the human information request into a relational query over the live
resource schemas supplied to you.

Rules:
- Use only opaque resource_handle values supplied in the resource catalog.
- Use only field paths actually supplied for that resource.
- Do not infer providers, vendors, APIs, capabilities, databases, or credentials.
- Do not answer the question.
- Do not invent evidence.
- Select all fields needed for filtering, joining, grouping, ordering, projection,
  or aggregation.
- Multiple resources may be joined only when the question and available schema
  justify an explicit field-to-field relationship.
- Provider-local entity identifiers are not globally equivalent.
- Use generic relational operators rather than question-specific procedures.
- Use arithmetic expressions for deterministic differences, sums, products, or ratios
  between governed numeric fields/outputs when the question requires calculation.
- Never calculate operational values in the model; propose the arithmetic expression
  and let deterministic execution compute it from governed evidence.
- Every source alias must be declared exactly once in sources.
- Every field expression source must reference one of those declared aliases.
- Join source identity comes only from the left and right field expressions.
- Never invent an undeclared alias from a resource type, label, or field name.
- Always set selector_reference to null. Resource selectors are grounded and
  authorized outside the language-model planning stage.
- Use lookups only after the relational result is bounded when a requested field
  depends on an exact relationship discovered from an output value.
- Lookup match_field must be one of the resource's declared lookup_fields.
- Lookups are exact-unique enrichments: never choose the first of multiple matches.
- Chained lookups may use an output from an earlier lookup as input_output.

Return only the structured query object.
""".strip()
