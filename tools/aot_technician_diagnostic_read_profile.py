"""Validate the exact source-controlled AOT observational diagnostics profile.

This is release configuration, not a command-execution permission or technician
identity assertion. The default is OFF. A future ON change requires separately
governed exact-release approval, and rollback always forces the empty profile.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

ALLOWED = frozenset({"off", "bounded-endpoint-observe-v1"})


def read_profile(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        raise PermissionError("AOT_DIAGNOSTIC_READ_PROFILE_NOT_REGULAR")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PermissionError("AOT_DIAGNOSTIC_READ_PROFILE_INVALID") from exc
    if not isinstance(data, dict) or set(data) != {"schema_version", "profile"}:
        raise PermissionError("AOT_DIAGNOSTIC_READ_PROFILE_INVALID")
    if data.get("schema_version") != "1.0" or data.get("profile") not in ALLOWED:
        raise PermissionError("AOT_DIAGNOSTIC_READ_PROFILE_NOT_APPROVED")
    return "" if data["profile"] == "off" else str(data["profile"])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    args = parser.parse_args()
    print(read_profile(args.source))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
