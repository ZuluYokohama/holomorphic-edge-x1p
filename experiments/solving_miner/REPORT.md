# hx1p integration qualification — 2026-11-30

The CPU research build is validated locally. Live trading and paid submissions remain disabled. No AST candidate was promoted.

## Build and runtime ISA checks

| Profile | make check | Python tests | ISA audit |
|---|---|---:|---|
| portable | PASS | 14/14 | PASS |
| native | PASS | 14/14 | PASS |

The numeric path test exercised scalar and AVX2/FMA kernels at dimensions 1–9 (18 cases). Portable VEX instructions are confined to the selected numeric kernel. No AVX-512 instructions were detected.

## Adapter status mapping

All 16 mapping/rejection checks passed.

| Backend | 10 | 30 | 0 | 20 |
|---|---|---|---|---|
| archive-r4 | optimum reported | feasible | unknown | UNSAT reported |
| workspace | feasible | optimum reported | unknown | UNSAT reported |

Signals and undocumented statuses are rejected. A corrupted hard-clause witness and truncated adapter output were rejected.

## Exhaustive small-instance oracle

Independent enumeration covers 62 formulas with sizes through 20 variables, wide costs, duplicate/tautological literals and UNSAT. r4 is explicitly forced rather than relying on tiny-instance defaults.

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

Total: **1,178 passed; zero failed**. This establishes these finite test outcomes, not universal solver correctness.

## Development / holdout ablations

Three counterbalanced development seeds and three predeclared holdout seeds. These are synthetic local formulas, not CoW/NEAR/APEX competition instances. Each solve has deterministic propagation/conflict fuel plus a 500-ms emergency wall bound; this table is not an 8-ms performance claim. Guidance construction and solve time are charged. Times below sum the three runs.

| Stage | Candidate | Cost B → C | ms B → C | Optima reported B → C | Gate |
|---|---|---:|---:|---|
| development | r4_full | 101236 → 101236 | 33.59 → 34.25 | 0 → 0 | not promoted |
| development | r4_guided | 101236 → 100807 | 34.40 → 32.42 | 0 → 0 | not promoted |
| development | without_blocker | 101236 → 102003 | 33.93 → 34.60 | 0 → 0 | not promoted |
| development | without_core | 101236 → 101159 | 35.36 → 14.46 | 0 → 0 | not promoted |
| development | without_minimize | 101236 → 101119 | 34.10 → 32.44 | 0 → 0 | not promoted |
| development | without_one_flip | 101236 → 102537 | 36.52 → 35.80 | 0 → 0 | not promoted |
| development | without_strata | 101236 → 103823 | 34.40 → 28.21 | 0 → 0 | not promoted |
| development | without_two_flip | 101236 → 101810 | 34.56 → 35.10 | 0 → 0 | not promoted |
| development | without_probe | 101236 → 101119 | 34.27 → 32.22 | 0 → 0 | not promoted |
| holdout | r4_full | 105475 → 105475 | 25.45 → 25.60 | 2 → 2 | not promoted |
| holdout | r4_guided | 105475 → 107233 | 24.97 → 32.00 | 2 → 2 | not promoted |
| holdout | without_blocker | 105475 → 105475 | 23.94 → 26.18 | 2 → 2 | not promoted |
| holdout | without_core | 105475 → 109041 | 24.23 → 16.62 | 2 → 0 | not promoted |
| holdout | without_minimize | 105475 → 106496 | 25.54 → 27.32 | 2 → 2 | not promoted |
| holdout | without_one_flip | 105475 → 106184 | 24.44 → 28.72 | 2 → 1 | not promoted |
| holdout | without_strata | 105475 → 106760 | 24.92 → 26.93 | 2 → 1 | not promoted |
| holdout | without_two_flip | 105475 → 105539 | 24.13 → 28.18 | 2 → 1 | not promoted |
| holdout | without_probe | 105475 → 107974 | 24.75 → 31.98 | 2 → 0 | not promoted |

PCG guidance regressed on holdout. Removing core extraction was faster but worsened holdout quality and optimum closure. The unchanged A/A control cannot promote itself through timing noise. No AST passed the complete promotion criteria.

## Capture, operational limits and missing resources

The bounded collector completed a three-event synthetic capture with zero drops. Hash-chain/zstd roundtrip, local WebSocket capture, feed joining, calendar boundaries, paper fees/slippage, borrow checks, cancellation cleanup, budget recovery and JoVin corruption controls passed.

The tick-lake mount, live SIP credentials, nvcc and QEMU/provisioned guest are unavailable. GPU offer code is optional, uncompiled and disabled. No Zebra sync, disk mounting, driver change or host network alteration occurred. No realized income has been measured. The nightly review is scheduled for 02:00 America/Chicago and skips unavailable real-data runs.

## Receipt SHA-256 hashes

These hashes cover file bytes, not the similarly named internal bundle-digest fields.

- `results/status_mapping.json`: `b370024ac0c81173fadc257510c2a314270914b3d747673e39d4b4c95d68ffca`
- `results/checks.json`: `52e36d142189397ffff2df4bf05ce7651ec4f31d8c540fedca24a158e0dbcd80`
- `results/qualification/oracle.json`: `1af9ac8b1a0e896bcf78291b3062d53387f737387d1b8dbe5d997371f2dd849c`
- `results/qualification/ablation_summary.json`: `62cc36d8ef39d5ba63a752a035c5904e359cd7004dfd083785a0fdbe7e8ac8e4`
- `results/qualification/manifest.json`: `0fc02907af30e6c9b2dcfba3a79d5a9105212df3a751bc919ea00c1b44500db6`
