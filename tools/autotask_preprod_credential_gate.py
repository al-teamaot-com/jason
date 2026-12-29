#!/usr/bin/env python3
"""Check isolation metadata only. Never open secret files or contact providers."""
import argparse
import json
from pathlib import Path

# Keep the original direct operator CLI while using the one reviewed implementation.
if __package__ in (None, ""):
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools.partner_preprod_native_launch import FORBIDDEN, check


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--directory', required=True, type=Path)
    args = parser.parse_args()
    result = check(args.directory)
    print(json.dumps(result, sort_keys=True))
    raise SystemExit(0 if result['ready'] else 1)


if __name__ == '__main__':
    main()
