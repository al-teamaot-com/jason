"""Materialize discovered raw field paths from governed orchestration evidence."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from .governed_query import (
    VerifiedQueryDataset,
    VerifiedQueryRecord,
)
from .open_world_query_planning import (
    OpenWorldQuerySource,
)
from .open_world_schema import (
    DiscoveredResourceSchema,
)


class OpenWorldEvidenceError(
    RuntimeError
):
    pass


@dataclass(frozen=True, slots=True)
class OpenWorldEvidenceMaterializer:
    max_records: int = 10000

    def materialize(
        self,
        *,
        source: OpenWorldQuerySource,
        resource: DiscoveredResourceSchema,
        results: Sequence[Any],
    ) -> VerifiedQueryDataset:
        records = []
        seen = 0
        coverage = []

        if source.resource_handle != resource.resource_handle:
            raise OpenWorldEvidenceError("governed evidence resource binding mismatch")

        if not results:
            raise OpenWorldEvidenceError("governed evidence result is missing")

        if source.collection_only and len(results) != 1:
            raise OpenWorldEvidenceError("count requires one complete collection result")
        for result in results:
            raw_status = getattr(result, "status", "")
            status = str(getattr(raw_status, "value", raw_status)).strip().casefold()

            if status not in {
                "succeeded",
                "success",
                "completed",
            }:
                raise OpenWorldEvidenceError("governed evidence execution did not succeed")

            result_provider = str(getattr(result, "provider_id", None) or "").strip()
            result_capability = str(getattr(result, "capability_name", None) or "").strip()

            if result_provider != resource.provider_id:
                raise OpenWorldEvidenceError(
                    "governed evidence provider "
                    "provenance mismatch"
                )

            if result_capability != resource.capability_name:
                raise OpenWorldEvidenceError(
                    "governed evidence capability "
                    "provenance mismatch"
                )

            execution_id = str(getattr(result, "execution_id", None) or "").strip()
            if not execution_id:
                raise OpenWorldEvidenceError("governed evidence execution identity is missing")

            output = getattr(
                result,
                "output",
                None,
            )

            if not isinstance(
                output,
                Mapping,
            ):
                raise OpenWorldEvidenceError("governed evidence output is missing")

            if "data" not in output or output["data"] is None:
                raise OpenWorldEvidenceError("governed evidence data is missing")
            complete = output.get("coverage_complete")
            if complete is not None and type(complete) is not bool:
                raise OpenWorldEvidenceError("governed evidence coverage is invalid")
            coverage.append(complete)

            data = output.get(
                "data"
            )

            items = (_count_records(data, resource) if source.collection_only else evidence_records(data))
            for index, item in enumerate(tuple(items)):
                if not isinstance(
                    item,
                    Mapping,
                ):
                    raise OpenWorldEvidenceError(
                        "governed evidence record shape is unsupported"
                    )

                facts = {}

                for path in source.field_paths:
                    found, value = _resolve_path(
                        item,
                        path,
                    )

                    if found:
                        facts[
                            path
                        ] = value

                if not facts:
                    raise OpenWorldEvidenceError(
                        "governed evidence record has no requested fields"
                    )

                local_id = _local_identity(
                    item,
                    index=index,
                )

                # Provider-local identifiers are deliberately namespaced.
                # They are NEVER treated as globally canonical identities.
                entity_id = (
                    resource.resource_handle
                    + ":"
                    + local_id
                )

                if seen >= self.max_records:
                    raise OpenWorldEvidenceError(
                        "governed evidence exceeds the complete-result bound"
                    )

                records.append(
                    VerifiedQueryRecord(
                        entity_id=entity_id,
                        resource_type=(
                            resource.resource_type
                        ),
                        facts=facts,
                        evidence_references=tuple(
                            f"{execution_id}:{path}"
                            for path in facts
                        ),
                    )
                )

                seen += 1

        return VerifiedQueryDataset(
            alias=source.alias,
            resource_type=(
                resource.resource_type
            ),
            records=tuple(
                records
            ),
            coverage_complete=(
                False if any(item is False for item in coverage)
                else True if all(item is True for item in coverage)
                else None
            ),
        )


def _count_records(data: Any, resource: DiscoveredResourceSchema) -> Sequence[Any]:
    # Exact registered connector collection key and common stable identity.
    fields = set(resource.count_identity_fields)
    if not resource.count_collection_key or not fields or not isinstance(data, Mapping):
        raise OpenWorldEvidenceError("count requires a registered record collection")
    rows = data.get(resource.count_collection_key)
    if not isinstance(rows, list):
        raise OpenWorldEvidenceError("count record collection missing or malformed")
    if any(key != resource.count_collection_key and isinstance(value, list)
           and all(isinstance(item, Mapping) for item in value) for key, value in data.items()):
        raise OpenWorldEvidenceError("ambiguous count record collection")
    seen = set()
    common = set(fields)
    for row in rows:
        if not isinstance(row, Mapping):
            raise OpenWorldEvidenceError("invalid record in count collection")
        present = set()
        for key in fields:
            value = row.get(key)
            if type(value) not in (int, str) or not str(value).strip():
                continue
            identity = (key, str(value).strip().casefold())
            if identity in seen:
                raise OpenWorldEvidenceError("duplicate count record identity")
            seen.add(identity)
            present.add(key)
        common.intersection_update(present)
        if not common:
            raise OpenWorldEvidenceError("count records lack a common stable identity")
    return rows


def evidence_records(data: Any) -> Sequence[Any]:
    """Select the same record root for schema sampling and query execution."""
    if isinstance(
        data,
        Mapping,
    ):
        for key in (
            "resource_matches",
            "items",
            "results",
            "records",
        ):
            value = data.get(
                key
            )

            if isinstance(
                value,
                Sequence,
            ) and not isinstance(
                value,
                (
                    str,
                    bytes,
                    bytearray,
                ),
            ):
                return value

        structural_collections = []
        for value in data.values():
            if (
                isinstance(value, Sequence)
                and not isinstance(value, (str, bytes, bytearray))
                and all(isinstance(item, Mapping) for item in value)
            ):
                structural_collections.append(value)

        # Generic fallback for a governed response that exposes exactly one
        # collection of record mappings under a provider-specific key. This
        # preserves the open-world boundary without teaching it domain names.
        if len(structural_collections) == 1:
            return structural_collections[0]

        return (
            data,
        )

    if isinstance(
        data,
        Sequence,
    ) and not isinstance(
        data,
        (
            str,
            bytes,
            bytearray,
        ),
    ):
        return data

    raise OpenWorldEvidenceError("governed evidence data shape is unsupported")


def _resolve_path(
    value: Any,
    path: str,
) -> tuple[
    bool,
    Any,
]:
    current = value

    for raw in path.split(
        "."
    ):
        segment = raw

        if segment.endswith(
            "[]"
        ):
            segment = segment[
                :-2
            ]

        if not isinstance(
            current,
            Mapping,
        ):
            return (
                False,
                None,
            )

        if segment not in current:
            return (
                False,
                None,
            )

        current = current[
            segment
        ]

    return (
        True,
        current,
    )


def _local_identity(
    item: Mapping[str, Any],
    *,
    index: int,
) -> str:
    # Structural identity hints are local only; no cross-provider equivalence
    # is inferred from them.
    for key in (
        "resolved_resource_id",
        "resource_id",
        "id",
    ):
        value = item.get(
            key
        )

        if value is not None:
            text = str(
                value
            ).strip()

            if text:
                return text

    return (
        "record-"
        + str(
            index
        )
    )
