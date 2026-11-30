# Journal fence contract for the local JSON admission successor

This source-only correction retains exact loop admission. It changes no worker,
barrier, provider, grant, execution, deployment or production trust state.

## Concrete integration failure

The complete isolated UID0 gate on `027852b332aab61313209e9837a0e4760e3e5d05`
reported 1,095 passes, one failure and the existing real-systemd CI-only skip.
The failure was the current-source journal fence test: the source fingerprint
had changed while the explicit reviewed contract set still held its predecessor.

The exact source comparison against `2063377f` establishes that only
`OperationalAutonomyMaintenance.tick` changed among the four pinned functions.
Commit `c984d42f7941b25909a9545e6d9aeeff4b2ee8b5` added one dictionary entry,
`source_admission=self._registered_source_admission`, to the synchronous
registered-ticket dispatcher call. The callback applies existing local queue,
status, scope and promotion eligibility. It performs no provider reads and does
not create authority. Initial-read failure, failed heartbeat publication,
synchronous maintenance completion and targeted-wake ordering are unchanged.

## Exact admitted source contracts

| Reviewed source | Contract SHA256 |
| --- | --- |
| Existing deployed legacy loop | `f3f7f29617f23df951dcab6fe353c9dd807f1b8d87377b65f97c6708a10a5a19` |
| Prior policy-consumer successor | `21ceaddae1bd8a648c071b76453e77e4d321c6aa6f27fcfe7cf9e3482128e6a5` |
| Same successor with local source-admission callback | `0f736b062a10c72ceda687f799985062ceb1ecaac7b48ab088822f54a13d597a` |

Both earlier contracts remain admitted. The validator still hashes the complete
ASTs of all four exact functions; it ignores no new fields or operations and
continues to deny unknown semantics.

The regression checks current source, reconstructs the exact predecessor by
removing only the one callback entry, and rejects a foreign callback, an
asynchronous tick and a false successful heartbeat. The existing drain, local
completion fence, original claim and retained-recovery tests remain selected by
the required Owner Objective workflow. Source admission is not live activation.
