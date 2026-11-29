# Catalog admission: signed Owner test successor

The finite authority workflow removes the legacy catalog self-grant write path.
The protected catalog test must therefore stop expecting a request without a
signed human decision to create or revoke grants immediately. Its reviewed
successor requires the canonical Owner gate and verifies that a catalog-only
identity cannot mutate grants. Canonical licensed Owner tests separately verify
issuance of a pending Teams plan, no grant before consent, and denial of the
Microsoft administrative identity. Integrated authority tests exercise original
signed Teams evidence, actual grant persistence and atomic audit, replay, expiry,
revocation, and interrupted-effect recovery.

The affected pinned file is
`implementation/mcp_service/tests/test_autotask_catalog_grant_admin.py`.
This is separate from `test_jason_licensed_owner_profile.py`.

| Review | Git commit | SHA-256 |
|---|---|---|
| Original Owner read canary | `4aa7b5fe5afb3c0948e7e18d9ca98e14a7cb891f` | `47b3419267a81928ca86a0aaa1ce655170a319acd2e3b98d5a2614f5af3a36ae` |
| Signed Owner authority successor | `ea7083a34fbefefc623c9af4d8c9646262a81b6f` | `c462fc541f07376e0e30d6346ccc35b5cc4802a7ef936b05e5ab568358b57a8b` |

The admission helper preserves both individually pinned revisions. It still
requires equality of the sealed and protected catalog-feature test, exact
matching bytes from the reviewed commit, and ancestry of that commit to the
independently verified live protected-main revision. The new successor is
rejected against prior protected main `2dd451de`; a draft PR does not authorize
it. Arbitrary edits and a forged reviewed blob remain rejected. The source PR
must preserve the reviewed commit in its ancestry.

No executable catalog module, catalog function scope, provider ACL, image,
release approval, live authority state or production admission record is
changed by this test-lineage reconciliation. The historical admission evidence
and previous test revision are retained.
