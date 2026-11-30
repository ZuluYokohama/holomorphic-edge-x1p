# hx1p guarded iteration 4 — 2026-11-30

The CPU research pipeline passed local checks. CDCL remains the admitted scanner operator. No candidate was promoted, no market execution occurred, and no verified income was established. The published delivery contains integration tooling and summary receipts; modified archive solver internals and raw traces stay local.

## Incumbent-cutoff correction

The exact iteration-2 core hash was reconstructed locally and failed the new regression: with true optimum 9 and strict cutoff 9 it returned `HX1P_OPTIMUM` at cost 15 after accepting an external incumbent outside that cutoff. The fix rejects any offered cost at/above the strict cutoff and any non-improving offer. The corrected restricted search reports no model strictly below the cutoff. That restricted UNSAT result does not assert original-formula UNSAT.

Both profiles pass **2,445 contract assertions**, including **672** combinations of default/custom/full policy, offered assignment, corrupt claim and strict cutoff. Independent raw-clause enumeration checks these finite small cases. Further checks cover bit packing, truncated readback, expired data, invalid literals, uint64/sentinel rejection and variable 256. No general proof follows from this finite suite.

## Optional Pascal hardware qualification

The isolated CUDA 12.9 / GCC 13.4 / Ubuntu 24.04 build sysroot compiles the experimental sm_61 worker on this host without changing installed packages, drivers or loader configuration. Current binary hashes, component locks, SASS audit and CPU fallback verification are in `results/cuda_build.json`. Default builds exclude CUDA. No FP8, Tensor, FP16 or FP64 device operations were found in the inspected cubins; host binaries pass the ISA audit.

Actual GTX 1060 testing completed **271 predeclared cases**: one charged warmup, widths 1–256 on a family with two active coupled variables, 12 injected API failures, an expired offer and an ordinary no-witness case. The latest attempt accepted **247 witnesses**, all checked by the independent out-of-process verifier. Every tested case balanced explicit device allocations and registered host buffers; peak explicit allocation was **82,280 bytes**. This excludes CUDA context/driver overhead. SIGTERM cancellation reaped the worker and released its observed driver context. Failed cleanup requires process termination before arena reuse.

**Latency qualification failed.** Widths 7, 14, 22, 32, 40, 43, 44, 51, 54 and 56 missed the fixed 1.5-ms offer window in the latest attempt. Two earlier attempts with the same binary also failed windows; their summaries are hash-bound by `results/hardware_history_manifest.json`. These failures are retained, and success across separate attempts is not stable deadline qualification. The observed CPU affinity was all eight logical CPUs, not deterministic four-core pinning. The fixture is not a broad-workload correctness or speedup claim.

### Time-charged cold GPU ablation

This historical screening used the exact experimental binary/source identity in `results/gpu_performance.json`, before the final no-witness classification and provenance refinements. Preparation, solve and disposal were charged; 20,000 propagation / 2,000 conflict fuel and an 8-ms target were fixed. Each baseline witness passed independent verification. Candidate setup expired before kernel launch and supplied no witness or objective credit.

| Development seed | CPU ms | GPU-enabled ms | GPU prepare ms | Decision |
|---|---:|---:|---:|---|
| 4101 | 7.810 | 91.895 | 91.635 | reject |
| 4103 | 8.006 | 68.191 | 67.962 | reject |
| 4107 | — | — | — | not opened after two regressions |
| Holdout 5101 / 5113 / 5119 | — | — | — | unopened |

One CPU run also exceeded 8 ms slightly. The cold per-solve GPU approach is rejected and **GPU admission remains false**. No production acceleration or income follows from warmed diagnostic witnesses.

## Build and runtime ISA checks

| Profile | make check | Python tests | AVX-512 |
|---|---|---:|---:|
| portable | PASS | 55/55 | 0 instructions |
| native | PASS | 55/55 | 0 instructions |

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
| development | r4_full | 101236 → 101236 | 35.09 → 32.92 | 0 → 0 | reject / no change |
| development | r4_guided | 101236 → 100807 | 33.13 → 32.18 | 0 → 0 | reject / no change |
| development | without_blocker | 101236 → 102003 | 33.18 → 35.89 | 0 → 0 | reject / no change |
| development | without_core | 101236 → 101159 | 33.79 → 13.98 | 0 → 0 | reject / no change |
| development | without_minimize | 101236 → 101119 | 33.77 → 31.14 | 0 → 0 | reject / no change |
| development | without_one_flip | 101236 → 102537 | 34.69 → 35.15 | 0 → 0 | reject / no change |
| development | without_strata | 101236 → 103823 | 33.73 → 26.82 | 0 → 0 | reject / no change |
| development | without_two_flip | 101236 → 101810 | 33.57 → 33.86 | 0 → 0 | reject / no change |
| development | without_probe | 101236 → 101119 | 34.15 → 33.92 | 0 → 0 | reject / no change |
| holdout | r4_full | 105475 → 105475 | 24.17 → 25.44 | 2 → 2 | reject / no change |
| holdout | r4_guided | 105475 → 107233 | 24.87 → 30.37 | 2 → 2 | reject / no change |
| holdout | without_blocker | 105475 → 105475 | 23.64 → 24.41 | 2 → 2 | reject / no change |
| holdout | without_core | 105475 → 109041 | 23.94 → 15.53 | 2 → 0 | reject / no change |
| holdout | without_minimize | 105475 → 106496 | 24.61 → 32.30 | 2 → 2 | reject / no change |
| holdout | without_one_flip | 105475 → 106184 | 25.12 → 28.45 | 2 → 1 | reject / no change |
| holdout | without_strata | 105475 → 106760 | 24.51 → 26.81 | 2 → 1 | reject / no change |
| holdout | without_two_flip | 105475 → 105539 | 24.49 → 27.67 | 2 → 1 | reject / no change |
| holdout | without_probe | 105475 → 107974 | 24.33 → 31.22 | 2 → 0 | reject / no change |

Guidance regressed holdout objective quality. Removing core extraction reduced time but lost two optimum closures and worsened cost on holdout. The unchanged A/A control cannot promote through noise. No feature ablation passed complete quality and timing gates. Scanner PCG remains removed.

## Historical streaming operator experiment

The historical iteration-2 96-observation synthetic scenario capture exercised the persistent framed scanner and fresh per-observation arena. The specialized direct 16-state reduction preserved all compared decisions and payoff vectors and passed external integer-minimum/one-hot checks. It nevertheless failed the second development group’s full runtime and 10% p95 requirement. Holdout remained unopened; the candidate is disabled. Cold requests and process startup are included in charged totals.

| Group | p95 request μs B → C | p95 C μs B → C | Charged ms B → C | Gate |
|---|---:|---:|---:|---|
| development 101 | 375.7 → 264.6 | 144.3 → 59.6 | 15.69 → 13.64 | PASS |
| development 103 | 287.0 → 275.3 | 104.1 → 60.8 | 14.05 → 15.01 | REJECT |
| Development 107 | — | — | — | not opened after rejection |
| Holdout 1009 / 1013 / 1019 | — | — | — | unopened |

These historical operator timings were not rerun for this correctness repair and do not qualify the new source. Fixture runs can never create an admitted policy. Production promotion also requires current binary/source/check/oracle identities and live-observation provenance. Complete-frame verification rejects truncated, trailing, excessive-window or corrupt replay data before admitting any prefix. Completed arm receipts survive pause/restart and are hash checked; changed campaigns cannot reuse spent holdout data.

## Shadow-paper and operational checks

Orders execute against the simulated book available after latency, with no future quote lookahead. End-of-stream pending orders reject. Duplicate intents, reused displayed liquidity, missing borrow costs, cash/collateral failures and modeled risk-floor breaches reject. Initial holdings without cost basis cannot create reported realized profit. The 16-state table checks its mathematical minimum and quote binding; its economic assumptions are not independently established market guarantees.

The calendar rejects November 26 and December 25, and rejects NYSE Arca regular-session fills at/after 13:00 ET on November 27 and December 24. Live transport is absent; setting LIVE_TRADING_ENABLED=true fails.

Failed bounded commands now preserve diagnostics for their caller and retain the failing exit code. Starting a new `make check` invalidates the prior admission receipt, so a failed check cannot leave a stale pass.

The singleton lock, exact 7,200-second crash-recovery boundary, timeout cleanup, abrupt direct-parent death, stale binaries/headers, manifest corruption, source resets and queue invalidation passed fault tests. Per-node abstraction resistance remains UNKNOWN; no measured spectral merit share, venue scorer G1–G7 result, income, or universal loss floor is inferred from these checks.

## Provenance and build freshness

Current qualification assignments and numeric traces are saved in pickle-free numeric NPZ files, with SHA-256 references in JSON. The qualification manifest covers 221 nested files. Verification rejects object arrays, mismatched numeric/JSON costs, corrupted hashes and escaped paths. GPU accepted assignments and raw traces likewise remain in local numeric NPZ receipts.

Build/check input snapshots reject source changes during execution. Partial ISA audits name only binaries rebuilt by the selected target, preventing unrelated stale executables from receiving a fresh audit. Child CPU affinity is observed rather than inferred from the controller. A local-only Git checkpoint preserves the full private source at `3e15a1594703b7d5a3097069596aa23370d6385d`; it has no remote. The published integration snapshot intentionally requires the local solver core and headers.

The loopback dashboard now displays GPU rejection, retained hardware failures, and cold dev/holdout status. HTTP allowlist, Host/Origin restrictions and private-path rejection pass automated tests; the rendered GPU view was also inspected locally.

## Resource readiness

The tick lake is not mounted; SIP credentials, a local Zebra RPC, QEMU and a locked guest image are unavailable. No real market capture, real-data development/holdout trial, official APEX G1–G7 score or verified income has been established. The untracked `zec_nov23_30_replay_receipt.json` contains assumed convergence profit rather than source-bound observations; it is excluded from admission and publication. In particular, a November 26 equity event does not override the implemented market-closure gate.

The requested offline 4-vCPU / 6-GiB virtio-serial APEX guest has not been provisioned or run. Driver 580.178.04 is preserved; no host driver, routing, kernel, mount or disk configuration was changed. The 7,200-second daily budget and singleton control remain enforced. The nightly 02:00 America/Chicago review records unavailable when real replay prerequisites are absent. See `READY_FOR_DATA.md` for the precise local inputs needed to unblock real validation. No AST operator was promoted; measured abstraction resistance and commercial merit remain UNKNOWN.

## Receipt SHA-256 hashes

These cover file bytes. Local HMAC anchoring establishes local integrity, not independent market-performance attestation.

- `results/checks.json`: `e6e56e46ca884370ad6488d775a036d1d3c4a582056135873ba46b2f3c1fc0dc`
- `results/status_mapping.json`: `b5e21df8520ba3afebf277a48e73cdfa714fdf645d58a3bf231e46b76213fea3`
- `results/offer_contract.json`: `857e7e60f5a1b83934e6b031582c76308a9c476be25110579c25c314dd7b60f0`
- `results/cutoff_regression.json`: `6350dc4a028bb2781089f09a80174f738eb502923aca5ac25438a9e37c7a9fbe`
- `results/cuda_build.json`: `27d155bb5d4cf438ede4ff8e2f43aa981315e57e4bd40672bc743d919f5d348a`
- `results/gpu_hardware.json`: `c22df5a21d31ffdf6daba77f36f8b2336c04e1fb21eecdd4e781c0801d693e12`
- `results/gpu_performance.json`: `3dbc41ee23b0551f91fc32dc45e03b93c77cac81bdda6a72c4b254a80c8ae598`
- `results/hardware_history_manifest.json`: `7f09472f4ad440848788c7685ae3095fba19c3b042eb66b8b8666909f44a2e3d`
- `results/provenance_validation.json`: `bd97ea0c21133df23d2a858b396cc2494368982f96fb3773e5bf5d34076c9af1`
- `results/completion_audit.json`: `4e972788012a16b65af98036eb053f20f4d014ba5784b4d9d5f9a8f54f7acd28`
- `results/qualification/oracle.json`: `1af9ac8b1a0e896bcf78291b3062d53387f737387d1b8dbe5d997371f2dd849c`
- `results/qualification/ablation_summary.json`: `413a9c198f027dce8f42cb2ad5618e036319d6979589ce0cd104cb1164ce2665`
- `results/qualification/manifest.json`: `1e3d42e3ca8ed3b41b7c53ea330ae8cecdfe5cead193391cd41e0aea392cf3cf`
- `results/evidence_seal.json`: `963427d459a459049953def285326a9fd3890bc8538a2bd74ac43752c8a4adb1`
