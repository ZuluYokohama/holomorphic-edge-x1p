# hx1p guarded iteration 3 — 2026-11-30

The CPU research pipeline passed local checks. CDCL remains the admitted scanner operator. No candidate was promoted, no market execution occurred, and no verified income was established. The published delivery contains integration tooling and summary receipts; modified archive solver internals and raw traces stay local.

## Incumbent-cutoff correction

The exact iteration-2 core hash was reconstructed locally and failed the new regression: with true optimum 9 and strict cutoff 9 it returned `HX1P_OPTIMUM` at cost 15 after accepting an external incumbent outside that cutoff. The fix rejects any offered cost at/above the strict cutoff and any non-improving offer. The corrected restricted search reports no model strictly below the cutoff. That restricted UNSAT result does not assert original-formula UNSAT.

Both profiles pass **2,445 contract assertions**, including **672** combinations of default/custom/full policy, offered assignment, corrupt claim and strict cutoff. Independent raw-clause enumeration checks these finite small cases. Further checks cover bit packing, truncated readback, expired data, invalid literals, uint64/sentinel rejection and variable 256. No general proof follows from this finite suite.

## Optional Pascal compilation

A user-local CUDA 12.9.86 SDK and build-only Ubuntu 24.04 sysroot now compile and link the optional executable. NVIDIA component hashes and Ubuntu package hashes/versions are in `results/cuda_build.json`. Native Ubuntu 26.04/glibc headers produced six incompatible math declarations; the isolated sysroot resolved that observed build failure. No system package, loader, driver, mount or persistent environment was changed.

The binary contains sm_61 cubins and passes the host ISA audit. SASS inspection found no forbidden FP16/FP8/Tensor/FP64 instructions. Its CPU-only fallback, with CUDA devices hidden and the offer flag disabled, produced independently verified optimum cost 9. **No GPU kernel has been executed**, and no GPU numerical, latency, allocation-failure or speedup claim is made. Hardware qualification remains required; admitted/default binaries exclude this path.

Pinned input/readback buffers and a completion event after both copies replace synchronous callback readback. Offer admission expires within the first 1.5 ms of the batch; the caller charges preparation and disposal. The planned explicit device allocation is capped at 128 MiB, with additional 256-variable/4,096-clause work bounds. Actual hardware deadline and cleanup behavior remain unverified.

The build uses CUDA 12.9 and GCC 13.4. NVIDIA removed Pascal offline compilation in CUDA 13; CUDA 12.9's supported host-compiler range excludes this machine's default GCC 15. See [NVIDIA's release notes](https://docs.nvidia.com/cuda/archive/13.0.0/cuda-toolkit-release-notes/index.html) and [supported compiler table](https://docs.nvidia.com/cuda/archive/12.9.1/cuda-installation-guide-linux/index.html). This is measured experimental build compatibility, not vendor qualification of Ubuntu 26.04.

## Build and runtime ISA checks

| Profile | make check | Python tests | AVX-512 |
|---|---|---:|---:|
| portable | PASS | 45/45 | 0 instructions |
| native | PASS | 45/45 | 0 instructions |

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
| development | r4_full | 101236 → 101236 | 33.47 → 32.93 | 0 → 0 | reject / no change |
| development | r4_guided | 101236 → 100807 | 33.19 → 33.91 | 0 → 0 | reject / no change |
| development | without_blocker | 101236 → 102003 | 33.56 → 36.17 | 0 → 0 | reject / no change |
| development | without_core | 101236 → 101159 | 33.92 → 14.68 | 0 → 0 | reject / no change |
| development | without_minimize | 101236 → 101119 | 32.45 → 30.68 | 0 → 0 | reject / no change |
| development | without_one_flip | 101236 → 102537 | 33.31 → 35.36 | 0 → 0 | reject / no change |
| development | without_strata | 101236 → 103823 | 34.06 → 27.98 | 0 → 0 | reject / no change |
| development | without_two_flip | 101236 → 101810 | 34.62 → 34.82 | 0 → 0 | reject / no change |
| development | without_probe | 101236 → 101119 | 32.87 → 32.49 | 0 → 0 | reject / no change |
| holdout | r4_full | 105475 → 105475 | 23.92 → 25.94 | 2 → 2 | reject / no change |
| holdout | r4_guided | 105475 → 107233 | 25.90 → 31.59 | 2 → 2 | reject / no change |
| holdout | without_blocker | 105475 → 105475 | 25.45 → 26.89 | 2 → 2 | reject / no change |
| holdout | without_core | 105475 → 109041 | 24.66 → 16.32 | 2 → 0 | reject / no change |
| holdout | without_minimize | 105475 → 106496 | 24.61 → 29.96 | 2 → 2 | reject / no change |
| holdout | without_one_flip | 105475 → 106184 | 24.61 → 29.36 | 2 → 1 | reject / no change |
| holdout | without_strata | 105475 → 106760 | 25.84 → 26.79 | 2 → 1 | reject / no change |
| holdout | without_two_flip | 105475 → 105539 | 24.43 → 32.02 | 2 → 1 | reject / no change |
| holdout | without_probe | 105475 → 107974 | 24.79 → 32.81 | 2 → 0 | reject / no change |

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

## Resource readiness

The tick lake is not mounted; SIP credentials, QEMU and a locked guest image are unavailable. CUDA now compiles only through the isolated SDK/sysroot described above; GPU hardware qualification remains pending and the path is excluded from admitted builds. The requested offline 4-vCPU / 6-GiB virtio-serial APEX guest has not been provisioned or run. Driver 580.178.04 is preserved; no host driver, network, kernel or disk configuration was changed. The nightly 02:00 America/Chicago review remains scheduled and records unavailable when real replay prerequisites are absent.

## Receipt SHA-256 hashes

These cover file bytes; HMAC anchoring is local integrity, not independent market-performance attestation.

- `results/checks.json`: `c2499022cf0ea0c3d0458d0d03c48097402e8859785246b66b915d3b242f1c1f`
- `results/status_mapping.json`: `48a5cfefe7ad3a7363a4d207598488a992a3f4e20f4967226f16312ba82df1db`
- `results/offer_contract.json`: `8fba8e1716b4d52224bbbc35a8cc22abdd5bf0f879842e9598f266f06d3741de`
- `results/cutoff_regression.json`: `6350dc4a028bb2781089f09a80174f738eb502923aca5ac25438a9e37c7a9fbe`
- `results/cuda_preflight.json`: `65d8ebeb5f1152357c7fe6e1ba9c60f635be71b21604b3df19be7164f05adc11`
- `results/cuda_build.json`: `c95813acf02f6f38f340c34f45cbb0315f604efc413b16da8a466686a9397d92`
- `results/completion_audit.json`: `195b80d22599277718914dc2fda6ad8c2560f5869f64377aa2982a50f7cfde13`
- `results/qualification/oracle.json`: `1af9ac8b1a0e896bcf78291b3062d53387f737387d1b8dbe5d997371f2dd849c`
- `results/qualification/ablation_summary.json`: `c9258bb30b21e65d0d2210d2403a96ce855b9fcf1e9a1a4afb892289c157c351`
- `results/qualification/manifest.json`: `a39024a89580f0cb235d9ac5465f567cbf427aaed3032fd618f27833c8959bef`
- `results/evidence_seal.json`: `f18d140e10321e3d99fd0d9e7d2b1ece4763b1302b219a4b1c1a943d388c3cb2`
