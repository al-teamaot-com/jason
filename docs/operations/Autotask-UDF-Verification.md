# Autotask typed UDF verification and write diagnostics

This shared connector repair applies to Owner generic entity mutations and
documented Swagger mutations. Source implementation and synthetic tests do not
establish production activation or a completed provider write.

## Configuration and verification

UDF names, types, precision, and category associations remain Autotask
configuration. Runtime verification uses metadata fetched from the provider,
never caller-supplied type hints or a customer-specific field list.

- Numeric UDFs compare exact decimal values: `500` equals `500.0000` and
  `0.001` equals `0.0010`. No rounding to currency precision is performed;
  `0.0011` does not equal `0.0010`.
- Date UDFs accept ISO dates, midnight ISO timestamps, and slash dates only
  when both supported day/month interpretations identify one calendar date.
  An ambiguous value such as `12/11/2026` remains unverified.
- Text and unknown types compare exactly. Leading zeroes in identifiers are
  significant. Null, empty string, and boolean values are not coerced.
- Missing requested fields, duplicate definitions or readback names, changed
  values, or uncertain dates cannot yield verified success.

Numeric field display precision is configured separately in Autotask. A rate
field requiring four decimals must retain that setting. Device category field
associations are also separate configuration; creating a global UDF definition
does not prove it is exposed on a particular device category.

## Troubleshooting without duplicate writes

The shared transport recognizes bounded scalar messages in Autotask's
`errors` array as well as existing provider error shapes. Governed mutation
audit records retain only allowlisted, bounded, redacted transport diagnostics:
HTTP status, provider error type/code/parameter/message, and provider trace ID.
Raw response bodies, headers, credentials, and exception text are not copied.

An uncertain write still raises `ProviderOutcomeIndeterminate`. A provider
acceptance followed by unsuccessful readback still raises
`AutotaskReadbackPending`; its accepted receipt remains in audit and a separate
`connector.mutation.verification_pending` event records safe diagnostics.
Neither path grants permission to retry a consumed execution.

For a failed or uncertain operation, correlate its exact approval and audit
events, read the exact provider target through an authorized full-record read,
and reconcile durable state before considering any new approved mutation.
Do not reset the approval ledger or infer that a server error means no effect.

## Release and acceptance

Use the existing protected review and exact production release process. Verify
the deployed revision, then perform an approved bounded operation and independent
full-record readback. Confirm fractional rates retain precision, required fields
are visible, and the intended business result is correct. Passing synthetic
tests alone is insufficient.

Code rollback uses the existing approved last-known-good release process.
Provider configuration or data changes require their own scoped reconciliation;
rolling back the runtime must not rewind meter baselines or duplicate billing.

Integration review: active PRs #3119 (draft Owner V2 helpers) and #2541 (bundle
membership) touch the same runtime file. Their reviewed heads merge cleanly with
this repair. Retain the live UDF metadata fetch and verification argument if
Swagger preflight/readback is extracted into helpers. Callers omitting metadata
retain strict comparison. This repair does not adopt draft V2 authority;
combined behavior must be revalidated at actual integration and release time.
