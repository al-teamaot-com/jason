"""Compare actual document bytes against already-authorized document roots.

The caller supplies Jason's existing governed listing and content-read ports.
This module grants no SharePoint access and never stores document contents.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import re
from typing import Any, Callable, Mapping, Sequence


@dataclass(frozen=True)
class DocumentDuplicateResult:
    # "not_found" is limited to the explicitly verified roots, at scan time.
    status: str
    item: tuple[str, str, str] | None = None


def find_duplicate_document(
    *, source: bytes, roots: Sequence[tuple[str, str, str | None]],
    scopes_complete: bool,
    list_children: Callable[..., Mapping[str, Any]],
    read_content: Callable[..., bytes],
    max_items: int, max_depth: int,
) -> DocumentDuplicateResult:
    if not isinstance(source, bytes):
        raise ValueError("document bytes are required")
    return find_duplicate_fingerprint(
        source_sha256=sha256(source).hexdigest(), source_size=len(source),
        roots=roots, scopes_complete=scopes_complete, list_children=list_children,
        read_content=read_content, max_items=max_items, max_depth=max_depth,
    )


def find_duplicate_fingerprint(
    *, source_sha256: str, source_size: int,
    roots: Sequence[tuple[str, str, str | None]], scopes_complete: bool,
    list_children: Callable[..., Mapping[str, Any]],
    read_content: Callable[..., bytes] | None, max_items: int, max_depth: int,
    read_fingerprint: Callable[..., Mapping[str, Any]] | None = None,
) -> DocumentDuplicateResult:
    """Find a byte-identical file without assuming names or formats match.

    Roots must come from the existing authorized SharePoint site inventory.
    A positive match can be returned despite an unrelated inaccessible root.
    A negative is returned only after every configured root and page was read;
    callers must not interpret an incomplete result as a new document.

    The caller must derive the fingerprint from actual bytes or independently
    authenticate a trusted provider's signed capture; a user-supplied hash
    alone is never evidence that the submitted document matches.
    """
    if (not isinstance(source_sha256, str)
            or re.fullmatch(r"[0-9a-f]{64}", source_sha256) is None
            or type(source_size) is not int or source_size < 0
            or not isinstance(roots, (list, tuple))
            or type(scopes_complete) is not bool
            or type(max_items) is not int or not 1 <= max_items <= 100000
            or type(max_depth) is not int or not 0 <= max_depth <= 128):
        raise ValueError("invalid bounded duplicate-check inputs")
    if not callable(read_content) and not callable(read_fingerprint):
        raise ValueError("governed content or fingerprint reader required")
    if any(not isinstance(root, tuple) or len(root) != 3
           or any(not isinstance(v, str) or not v.strip() for v in root[:2])
           or (root[2] is not None and (not isinstance(root[2], str) or not root[2].strip()))
           for root in roots):
        raise ValueError("exact authorized SharePoint roots are required")

    wanted = bytes.fromhex(source_sha256)
    pending = [(site, drive, folder, 0) for site, drive, folder in roots]
    visited: set[tuple[str, str, str | None]] = set()
    complete = scopes_complete and bool(roots)
    checked = 0
    while pending:
        site, drive, folder, depth = pending.pop()
        key = (site, drive, folder)
        if key in visited:
            # A repeated folder can indicate a cycle or an overlapping scope.
            # Do not make a negative completeness claim for an anomalous tree.
            complete = False
            continue
        visited.add(key)
        try:
            page = list_children(site_id=site, drive_id=drive, folder_id=folder)
        except (PermissionError, LookupError, OSError, ValueError, RuntimeError):
            complete = False
            continue
        if (not isinstance(page, Mapping) or page.get("coverage_complete") is not True
                or page.get("@odata.nextLink") or page.get("next_page_cursor")
                or not isinstance(page.get("items"), (list, tuple))
                or page.get("site_id") != site or page.get("drive_id") != drive):
            complete = False
            continue
        for item in page["items"]:
            checked += 1
            if checked > max_items:
                return DocumentDuplicateResult("incomplete")
            if (not isinstance(item, Mapping) or not isinstance(item.get("id"), str)
                    or not item["id"].strip() or "remoteItem" in item):
                complete = False
                continue
            is_folder = isinstance(item.get("folder"), Mapping)
            is_file = isinstance(item.get("file"), Mapping)
            if is_folder == is_file:
                complete = False
                continue
            if is_folder:
                if depth >= max_depth:
                    complete = False
                else:
                    pending.append((site, drive, item["id"], depth + 1))
                continue
            size = item.get("size")
            if type(size) is not int or size < 0:
                complete = False
                continue
            if size != source_size:
                continue
            try:
                if read_fingerprint is not None:
                    result = read_fingerprint(site_id=site, drive_id=drive, item_id=item["id"])
                    if (not isinstance(result, Mapping) or result.get("site_id") != site
                            or result.get("drive_id") != drive or result.get("item_id") != item["id"]
                            or result.get("byte_length") != size
                            or not isinstance(result.get("sha256"), str)
                            or re.fullmatch(r"[0-9a-f]{64}", result["sha256"]) is None):
                        complete = False
                    elif result["sha256"] == source_sha256:
                        return DocumentDuplicateResult("duplicate", (site, drive, item["id"]))
                    continue
                data = read_content(site_id=site, drive_id=drive, item_id=item["id"])
            except (PermissionError, LookupError, OSError, ValueError, RuntimeError):
                complete = False
                continue
            if not isinstance(data, bytes) or len(data) != size:
                complete = False
            elif sha256(data).digest() == wanted:
                return DocumentDuplicateResult("duplicate", (site, drive, item["id"]))
    return DocumentDuplicateResult("not_found" if complete else "incomplete")
