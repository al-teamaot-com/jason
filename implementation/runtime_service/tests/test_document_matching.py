from jason_runtime.document_matching import find_duplicate_document


def scan(source, tree, contents, *, scopes_complete=True, max_items=100, max_depth=10):
    def children(*, site_id, drive_id, folder_id):
        key = (site_id, drive_id, folder_id)
        value = tree[key]
        if isinstance(value, Exception):
            raise value
        return {"site_id": site_id, "drive_id": drive_id,
                "items": value, "coverage_complete": True}

    def read(*, site_id, drive_id, item_id):
        value = contents[(site_id, drive_id, item_id)]
        if isinstance(value, Exception):
            raise value
        return value

    return find_duplicate_document(
        source=source, roots=[("site", "drive", None)], scopes_complete=scopes_complete,
        list_children=children, read_content=read, max_items=max_items, max_depth=max_depth,
    )


def test_same_file_in_nested_folder_with_different_name_is_duplicate():
    data = b"purchase-order-content"
    tree = {("site", "drive", None): [{"id": "folder", "folder": {}}],
            ("site", "drive", "folder"): [
                {"id": "file", "name": "renamed.docx", "size": len(data), "file": {}}]}
    result = scan(data, tree, {("site", "drive", "file"): data})
    assert result.status == "duplicate"
    assert result.item == ("site", "drive", "file")


def test_different_contents_with_same_size_are_not_a_duplicate():
    tree = {("site", "drive", None): [{"id": "file", "size": 3, "file": {}}]}
    assert scan(b"one", tree, {("site", "drive", "file"): b"two"}).status == "not_found"


def test_inaccessible_or_incomplete_scope_never_claims_a_document_is_new():
    tree = {("site", "drive", None): [{"id": "file", "size": 3, "file": {}}]}
    assert scan(b"one", tree, {("site", "drive", "file"): PermissionError()}).status == "incomplete"
    assert scan(b"one", tree, {("site", "drive", "file"): b"two"},
                scopes_complete=False).status == "incomplete"
    assert scan(b"one", {("site", "drive", None): PermissionError()}, {}).status == "incomplete"


def test_positive_match_does_not_require_an_unrelated_failed_root():
    tree = {("site", "drive", None): [
        {"id": "bad", "folder": {}}, {"id": "file", "size": 3, "file": {}}]}
    assert scan(b"one", tree, {("site", "drive", "file"): b"one"}).status == "duplicate"


def test_folder_limits_and_unrecognized_items_are_incomplete():
    tree = {("site", "drive", None): [{"id": "folder", "folder": {}}]}
    assert scan(b"one", tree, {}, max_depth=0).status == "incomplete"
    tree = {("site", "drive", None): [{"id": "a", "size": 1, "file": {}},
                                      {"id": "b", "size": 1, "file": {}}]}
    assert scan(b"one", tree, {}, max_items=1).status == "incomplete"
    tree = {("site", "drive", None): [{"id": "remote", "size": 3,
                                        "file": {}, "remoteItem": {}}]}
    assert scan(b"one", tree, {}).status == "incomplete"


def test_cycle_or_unread_page_cannot_prove_a_document_is_new():
    tree = {("site", "drive", None): [{"id": "folder", "folder": {}}],
            ("site", "drive", "folder"): [{"id": "folder", "folder": {}}]}
    assert scan(b"one", tree, {}).status == "incomplete"

    for continuation in ("@odata.nextLink", "next_page_cursor"):
        result = find_duplicate_document(
            source=b"one", roots=[("site", "drive", None)], scopes_complete=True,
            list_children=lambda **_: {"site_id": "site", "drive_id": "drive", "items": [],
                                        "coverage_complete": True, continuation: "next"},
            read_content=lambda **_: b"", max_items=100, max_depth=10,
        )
        assert result.status == "incomplete"
