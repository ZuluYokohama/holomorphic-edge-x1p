# hx1p guarded iteration 2 — 2026-11-30

The CPU research pipeline passed local checks. CDCL remains the admitted scanner operator. No candidate was promoted, no market execution occurred, and no verified income was established. The published delivery contains integration tooling and summary receipts; modified archive solver internals and raw traces stay local.

## Build and runtime ISA checks

| Profile | make check | Python tests | AVX-512 |
|---|---|---:|---:|
| portable | PASS | 39/39 | 0 instructions |
| native | PASS | 39/39 | 0 instructions |

The portable baseline uses x86-64; the isolated AVX2/FMA kernel dispatches on both runtime features. Native uses Skylake with AVX-512 disabled. Scalar and AVX2 paths were exercised at odd and even dimensions 1–9. A CPUID-masked KVM guest has not been run.

## Adapter status mapping

| Backend | 10 | 30 | 0 | 20 |
|---|---|---|---|---|
| archive-r4 | optimum reported | feasible | unknown | UNSAT reported |
| workspace | feasible | optimum reported | unknown | UNSAT reported |

All 16 mapping/rejection cases passed. Signals, undocumented statuses and truncated JSON reject. An independently checked witness with a flipped hard-clause bit rejects. Inputs are copied into bounded tmpfs staging (8 MiB input ceiling); quota failure and uint64 weight overflow reject. Solver stdout does not establish optimality for arbitrary instances.

## Exhaustive small-instance oracle

Independent full enumeration covers 62 formulas through V=20, including wide objective totals, UNSAT, duplicates and tautologies. Explicit custom/full flags bypass the archive’s small-instance default. These are finite tests, not a universal proof.

| Configuration | Pass | Fail |
|---|---:|---:|
| custom_baseline | 62 | 0 |
| default | 62 | 0 |
| only_blocker | 62 | 0 |
| only_core | 62 | 0 |
| only_guidance | 62 | 0 |
| only_minimize | 62 | 0 |
| only_one_flip | 62 | 0 |
| only_probe | 62 | 0 |
| only_strata | 62 | 0 |
| only_two_flip | 62 | 0 |
| r4_full | 62 | 0 |
| without_blocker | 62 | 0 |
| without_core | 62 | 0 |
| without_guidance | 62 | 0 |
| without_minimize | 62 | 0 |
| without_one_flip | 62 | 0 |
| without_probe | 62 | 0 |
| without_strata | 62 | 0 |
| without_two_flip | 62 | 0 |

Total: **1,178 passed; 0 failed**.

## Development / holdout ablation table

Each row sums three paired synthetic seeds. Deterministic propagation/conflict fuel and a separate 500-ms emergency bound apply; PCG construction and solve are charged. These are development diagnostics, not 8-ms venue results. The six fixed synthetic seeds were used in the prior iteration as well, so this table is a reproducibility regression check, not fresh unseen external validation.

| Stage | Candidate | Cost B → C | Total ms B → C | Optima reported B → C | Decision |
|---|---|---:|---:|---:|---|
| development | r4_full | 101236 → 101236 | 33.51 → 33.62 | 0 → 0 | reject / no change |
| development | r4_guided | 101236 → 100807 | 34.04 → 31.47 | 0 → 0 | reject / no change |
| development | without_blocker | 101236 → 102003 | 33.31 → 34.49 | 0 → 0 | reject / no change |
| development | without_core | 101236 → 101159 | 32.64 → 14.30 | 0 → 0 | reject / no change |
| development | without_minimize | 101236 → 101119 | 33.79 → 31.71 | 0 → 0 | reject / no change |
| development | without_one_flip | 101236 → 102537 | 33.64 → 34.93 | 0 → 0 | reject / no change |
| development | without_strata | 101236 → 103823 | 32.94 → 27.83 | 0 → 0 | reject / no change |
| development | without_two_flip | 101236 → 101810 | 32.78 → 33.75 | 0 → 0 | reject / no change |
| development | without_probe | 101236 → 101119 | 34.42 → 33.28 | 0 → 0 | reject / no change |
| holdout | r4_full | 105475 → 105475 | 24.32 → 24.45 | 2 → 2 | reject / no change |
| holdout | r4_guided | 105475 → 107233 | 23.81 → 30.54 | 2 → 2 | reject / no change |
| holdout | without_blocker | 105475 → 105475 | 24.37 → 25.08 | 2 → 2 | reject / no change |
| holdout | without_core | 105475 → 109041 | 24.00 → 15.32 | 2 → 0 | reject / no change |
| holdout | without_minimize | 105475 → 106496 | 23.81 → 24.98 | 2 → 2 | reject / no change |
| holdout | without_one_flip | 105475 → 106184 | 24.59 → 29.69 | 2 → 1 | reject / no change |
| holdout | without_strata | 105475 → 106760 | 25.37 → 28.19 | 2 → 1 | reject / no change |
| holdout | without_two_flip | 105475 → 105539 | 26.55 → 31.09 | 2 → 1 | reject / no change |
| holdout | without_probe | 105475 → 107974 | 24.29 → 32.30 | 2 → 0 | reject / no change |

Guidance regressed holdout objective quality. Removing core extraction reduced time but lost two optimum closures and worsened cost on holdout. The unchanged A/A control cannot promote through noise. No feature ablation passed complete quality and timing gates. Scanner PCG remains removed.

## Streaming operator experiment

A separate 96-observation synthetic scenario capture exercised the persistent framed scanner and fresh per-observation arena. The specialized direct 16-state reduction preserved all compared decisions and payoff vectors and passed external integer-minimum/one-hot checks. It nevertheless failed the second development group’s full runtime and 10% p95 requirement. Holdout remained unopened; the candidate is disabled. Cold requests and process startup are included in charged totals.

| Group | p95 request μs B → C | p95 C μs B → C | Charged ms B → C | Gate |
|---|---:|---:|---:|---|
| development 101 | 375.7 → 264.6 | 144.3 → 59.6 | 15.69 → 13.64 | PASS |
| development 103 | 287.0 → 275.3 | 104.1 → 60.8 | 14.05 → 15.01 | REJECT |
| Development 107 | — | — | — | not opened after rejection |
| Holdout 1009 / 1013 / 1019 | — | — | — | unopened |

Fixture runs can never create an admitted policy. Production promotion also requires current binary/source/check/oracle identities and live-observation provenance. Complete-frame verification rejects truncated, trailing, excessive-window or corrupt replay data before admitting any prefix. Completed arm receipts survive pause/restart and are hash checked; changed campaigns cannot reuse spent holdout data.

## Shadow-paper and operational checks

Orders execute against the simulated book available after latency, with no future quote lookahead. End-of-stream pending orders reject. Duplicate intents, reused displayed liquidity, missing borrow costs, cash/collateral failures and modeled risk-floor breaches reject. Initial holdings without cost basis cannot create reported realized profit. The 16-state table checks its mathematical minimum and quote binding; its economic assumptions are not independently established market guarantees.

The calendar rejects November 26 and December 25, and rejects NYSE Arca regular-session fills at/after 13:00 ET on November 27 and December 24. Live transport is absent; setting LIVE_TRADING_ENABLED=true fails.

The singleton lock, exact 7,200-second crash-recovery boundary, timeout cleanup, abrupt direct-parent death, stale binaries/headers, manifest corruption, source resets and queue invalidation passed fault tests. Per-node abstraction resistance remains UNKNOWN; no measured spectral merit share, venue scorer G1–G7 result, income, or universal loss floor is inferred from these checks.

## Resource readiness

The tick lake is not mounted; SIP credentials, nvcc, QEMU and a locked guest image are unavailable. GPU incumbent code is uncompiled, unvalidated and excluded from admitted builds. The requested offline 4-vCPU / 6-GiB virtio-serial APEX guest has not been provisioned or run. Driver 580.178.04 is preserved; no host driver, network, kernel or disk configuration was changed. The nightly 02:00 America/Chicago review remains scheduled and records unavailable when real replay prerequisites are absent.

## Receipt SHA-256 hashes

These digest file bytes; local HMAC anchoring is an integrity mechanism, not an independent performance attestation.
- `results/checks.json`: `016c4a02aaf2a9c49a992c27e5382d762c6dbac2db84bbb199c29f9d6f6a9658`
- `results/status_mapping.json`: `98da2153a36b694019469c283556e51ce6872b5635cebb935dc96e65a074a593`
- `results/qualification/oracle.json`: `1af9ac8b1a0e896bcf78291b3062d53387f737387d1b8dbe5d997371f2dd849c`
- `results/qualification/ablation_summary.json`: `3d0d77179add1c4cd1367b9ff78096a627752e126c6a30549729884e9d54fa39`
- `results/qualification/manifest.json`: `c3d05665e96b1715c3462ce7e8f24578b2c511f05c7b64fc40dea8ca3a05c43a`
- `results/operator_fixture_summary.json`: `aaf5cf743de740b9fe901d2c4375d3e362c1f613284a9b8497fd05dd3a54b2be`

- `results/ui_checks.json`: `61e67d2e55d25b9957015f4a4634fc4dcb6fc4dbc9d7ba469cb5c4dc2d8b379a`
- `results/evidence_seal.json`: `3a045a57f1fe23e51520f06a689ca9c36fc3dee9b35cbbad8688cb3d4d0e2723`
