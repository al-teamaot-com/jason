"""Shared shape guard for bounded JSON read-only diagnostic record batches.

A valid shape is not evidence of provider authenticity, freshness, identity,
completeness, or execution authority. Callers must verify those independently.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def bounded_record_shape(value: Any, *, maximum: int, nonempty: bool = False) -> bool:
    """Reject strings, objects and malformed rows instead of silently skipping them."""
    return (type(maximum) is int and maximum > 0
            and type(value) in (list, tuple)
            and (not nonempty or bool(value))
            and len(value) <= maximum
            and all(isinstance(row, Mapping) for row in value))
