# Exact production profile routing

Status: local source integration. Domain implementations and independent reviews remain prerequisites. This change grants no authority and admits no live action.

The original signed Owner plan, private Root review store, queue, fixed launcher and independent action closure remain the execution path. Production version 1 and maintenance contracts cannot select production version 2 actions.

| Action | Schema | Private prepare payload | Same source allowed |
| --- | --- | --- | --- |
| RELEASE-EXACT-TICKET-CORE-POLICY-CONSUMER | ticket-core-policy-consumer-release-v1 | None | No |
| ALIGN-EXACT-JSON-REGISTRY-CONSUMERS | json-registry-consumer-alignment-v1 | None | Only this exact data/configuration profile |
| PUBLISH-EXACT-EXTERNAL-TICKET-JSON-SELECTION | external-ticket-json-selection-v1 | Bounded selection_policy | Only this exact policy profile |

All three use component coordinated-release and release.production.native.promote@2.0.0. Each exact action/schema/component/contract must be independently admitted in the pinned schema-3 closure. Source support alone is not admission.

Only external publication carries a private selection object through prepare. Signed step arguments carry its canonical SHA-256 and immutable scope. Caller paths, SQL, commands, modules, images and environment payloads are not admitted. The issuer compares the returned digest with the requested object; the Root worker independently compares it with the retained scope.

The launcher routes only three literal action/schema pairs to pinned domain implementations. Unknown and crossed pairs are denied. The original Ticket Core prepare format remains supported for its image-release action. The Runtime/MCP-only maintenance publisher retains its external ticket-hold denial.

The common reviewed-profile serializer permits same-source review only for registry alignment and external publication. Those domain plans must independently prove unchanged consumer images. Ticket Core image replacement still requires distinct candidate and rollback identities. No other production or maintenance action gains an exception.

Each domain must make its complete effect, global admission pause/restoration, data preservation and hold transitions visible within the bounded Owner review. Oversized or incomplete reviews must fail. A hash alone is not the explanation of a production change.

## Verification

The focused combined run passed 154 tests, with no failures or skips. It exercises native issuer/review validation, private canonical Root retention, original Ticket Core signed-claim tests, existing Runtime/MCP prepare and common profile rules. Adversarial cases cover wrong contracts, crossed selectors, unknown modules, raw payloads/paths, changed digests and Owner identity, missing selection data and substituted Root profiles. Prepare creates no approval or execution.

Evidence: /srv/jason/archive/engineering-artifacts/json-governed-admin-20261129.cb59qxfn/production-routing-i3pl41ok/final-command.json, final.log and final.xml. Earlier command attempts retain harness errors from an incorrect temporary directory and missing import path; both were corrected without weakening the disposable-store guard. The later same-source serializer failure identified the required shared admission exception.

The release workflow now includes the new transport/Root tests and actual worker-readback tests. Integrated source-closure and domain verification is still required after all implementations exist. No live publication, grant, policy write, registry move, container replacement or operational acceptance occurred.

## Actual command-line entry point

An additional review found that the real issuer CLI still exposed only maintenance action choices, despite accepting production profiles through its Python function. The CLI now admits the same three exact production action/schema pairs, accepts bounded private policy input only for external publication, and rejects crossed components or schemas before constructing the application. The real argparse/stdin/prepare/review path and prior production selectors passed **57 focused tests**, with no failures or skips. Evidence: cli-final-command.json, cli-final.log and cli-final.xml in the same archive. These counts overlap the earlier focused suite and must not be added.
