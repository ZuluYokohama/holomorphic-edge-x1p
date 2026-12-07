# Holomorphic Edge X1P pipeline verdict

Gate 0 **pass** on native Windows ARM64.

| Gate | Scope | State |
| --- | --- | --- |
| 0 | Native build and anti-stub checks | pass |
| 1 | Concurrent pilot | pass |
| 2 | Adreno dispatch determinism | pass |
| 3 | Resumable study | pass |
| 4 | Tri-silicon numerical comparison | pending |
| 5a | MaxSAT Evaluation pilot against 6 external solvers | pass (evidence complete). HX does not lead. See [GATE5A_VERDICT.md](GATE5A_VERDICT.md). |

On the 18 instances where every solver ran cleanly, HX r2.1 scores 0.47 [0.31, 0.64]. That is level with HiGHS at 0.55 and well behind tt-open-wbo-inc, SPB and NuWLS at 0.92–0.94. The scored r1 build scores 0.09. On all 32 instances, HX r2.1 scores 0.38 [0.26, 0.51], against 0.90–0.93 for the leaders.

| Gate 0 check | State |
| --- | --- |
| `cpu` | pass |
| `hardware` | pass |
| `numeric` | pass |
| `wcnf` | pass |
| `witness_roundtrip` | pass |

The Adreno control exercises two host-mapped slices with a device write and host readback. The Hexagon control establishes v73 backend, device, and context initialization. The Gate 0 equilibration and 229-chain comparisons are software controls.

[Raw report](mission_lab/runs/20261129T090436Z-3d7f4c27/gate0/gate0.json) · [Authenticated replay](mission_lab/runs/20261129T090436Z-3d7f4c27/replay.json)

## Concurrent native pilot

Gate 1 completed 240 of 240 passing runs.
CPU-only won 18 paired cost comparisons and 163 paired time-to-first-verified-feasible comparisons.
The maximum observed CPU entry latency on passing runs was 30.8 µs after the QPC origin.

[Raw Gate 1 report](mission_lab/runs/20261129T090436Z-3d7f4c27/gate1/gate1.json) · [Paired comparisons](mission_lab/runs/20261129T090436Z-3d7f4c27/gate1-comparisons.csv) · [All CPU-only wins](mission_lab/runs/20261129T090436Z-3d7f4c27/gate1-cpu-only-wins.csv)

## Adreno determinism and guard controls

Gate 2 recorded 20 of 20 passing live trials and 10 bit-exact fused/sliced pairs.
The paired evidence covers full-width election, the step 32/40/48 stagnation sequence, inactive lanes, mapped-buffer and arena guards, and reverse incumbent injection.
The same receipt chain binds the Gate 1 predecessor, the archived source revisions, and separate-process verification of credited witnesses.

[Raw Gate 2 report](mission_lab/runs/20261129T090436Z-3d7f4c27/gate2/gate2.json)

## Resumable native study

Gate 3 passed with 768 committed trials across 96 frozen cases, four arms, and 10 s and 30 s deadlines.
The controller retained 384 completed slots, interrupted slot 385, waited for 3 observed Job members to signal, and settled for 1.25 s before resuming the pending slot.
The two-second preflight measured 24.137 J on SYS. Meter-derived and cooked PDH power were 11.967 W and 11.967 W. All 3 live test Job members exited on close.

Native EMI device open returned Windows status 5. PDH supplied the SYS measurements.

[Authenticated Gate 3 report](mission_lab/runs/20261129T090436Z-3d7f4c27/gate3/gate3.json) · [Raw Windows preflight](mission_lab/runs/20261129T090436Z-3d7f4c27/gate3/preflight/preflight.json) · [Interrupt and resume evidence](mission_lab/runs/20261129T090436Z-3d7f4c27/gate3/interrupt-resume.json)

### Campaign provenance

The original campaign committed 9 trials before the Adreno watchdog failure at slot 010, attempt 01. The restarted campaign reran the full paired schedule from slot 1. The original commits and the failed attempt are excluded from all study statistics. [Signed campaign history](mission_lab/runs/20261129T090436Z-3d7f4c27/gate3/campaign-history/a2fa3a5616442c933b0e6bd5736916185532a24e6b8a18ab050b9ed428d0fc4e/history-receipt.json) · [Watchdog evidence](mission_lab/runs/20261129T090436Z-3d7f4c27/gate3/hardware-recovery/slot-010-01-watchdog.json)

Arm A used the original calibrated coordinator, SHA-256 `20738337eb2cafcdfb80d087d42ab2fec1d3a1f07817d0381ded54397693541e`. Arms B, C, and D used the corrected accelerator coordinator, SHA-256 `22b105063150fa529e3327710e73ea80b5b91d351caa12ad38fd88805581b201`, with the corrected Adreno kernel. The 96 frozen fixtures, paired seeds, and calibration were retained. [Original calibration](mission_lab/runs/20261129T090436Z-3d7f4c27/gate3/calibration/calibration.json)

### Interrupted study attempts

The scored campaign retained 4 interrupted attempts, including 0 QNN graph-creation retries for status 4000 before first execution.

| Slot | Attempt | Recorded reason |
| --- | --- | --- |
| 133 | 1 | AC or suspend discontinuity |
| 134 | 1 | AC or suspend discontinuity |
| 146 | 1 | AC or suspend discontinuity |
| 385 | 1 | deliberate live checkpoint |

### Feasibility, timing, and objective quality

TTFF is the time to the first independently verified feasible witness. A trial without an on-time witness is right-censored at its deadline. The score uses the best verified study cost for the same case. The normalized AUC integrates the verified score through the scheduled deadline.

[All 40 cohorts with unrounded values](mission_lab/runs/20261129T090436Z-3d7f4c27/gate3-cohorts.csv)

| Family | Arm | Budget s | Feasible / N | Wilson 95% | Censored | KM median TTFF s | Observed median TTFF s | Restricted mean TTFF s | Mean score | Mean normalized AUC |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| F1_SPECTRUM_KCOL | A | 10 | 24/24 | 0.862–1.000 | 0 | 0.1122 | 0.1123 | 0.1241 | 0.9889 | 0.9301 |
| F1_SPECTRUM_KCOL | A | 30 | 24/24 | 0.862–1.000 | 0 | 0.04462 | 0.0463 | 0.1328 | 0.9989 | 0.9696 |
| F1_SPECTRUM_KCOL | B | 10 | 0/24 | 0.000–0.138 | 24 | — | — | 10 | 0 | 0 |
| F1_SPECTRUM_KCOL | B | 30 | 0/24 | 0.000–0.138 | 24 | — | — | 30 | 0 | 0 |
| F1_SPECTRUM_KCOL | C | 10 | 24/24 | 0.862–1.000 | 0 | 0.1365 | 0.1387 | 0.1506 | 0.9863 | 0.9289 |
| F1_SPECTRUM_KCOL | C | 30 | 24/24 | 0.862–1.000 | 0 | 0.08692 | 0.09671 | 0.1315 | 1 | 0.9714 |
| F1_SPECTRUM_KCOL | D | 10 | 24/24 | 0.862–1.000 | 0 | 0.07485 | 0.08968 | 0.12 | 0.9893 | 0.939 |
| F1_SPECTRUM_KCOL | D | 30 | 24/24 | 0.862–1.000 | 0 | 0.1065 | 0.1068 | 0.1206 | 1 | 0.9771 |
| F2_HAZARD_SENSOR | A | 10 | 24/24 | 0.862–1.000 | 0 | 0.112 | 0.1122 | 0.1128 | 0.9141 | 0.8925 |
| F2_HAZARD_SENSOR | A | 30 | 24/24 | 0.862–1.000 | 0 | 0.1142 | 0.1157 | 0.1237 | 0.915 | 0.9071 |
| F2_HAZARD_SENSOR | B | 10 | 24/24 | 0.862–1.000 | 0 | 0.8884 | 0.9406 | 1.186 | 0.9584 | 0.831 |
| F2_HAZARD_SENSOR | B | 30 | 24/24 | 0.862–1.000 | 0 | 0.9156 | 0.9594 | 1.203 | 0.9751 | 0.924 |
| F2_HAZARD_SENSOR | C | 10 | 24/24 | 0.862–1.000 | 0 | 0.06966 | 0.07253 | 0.1057 | 0.9972 | 0.9472 |
| F2_HAZARD_SENSOR | C | 30 | 24/24 | 0.862–1.000 | 0 | 0.0781 | 0.07871 | 0.1174 | 0.9994 | 0.9813 |
| F2_HAZARD_SENSOR | D | 10 | 24/24 | 0.862–1.000 | 0 | 0.1071 | 0.1146 | 0.148 | 0.9972 | 0.95 |
| F2_HAZARD_SENSOR | D | 30 | 24/24 | 0.862–1.000 | 0 | 0.1294 | 0.134 | 0.1498 | 0.9994 | 0.9804 |
| F3_COALITION_HYPER | A | 10 | 24/24 | 0.862–1.000 | 0 | 0.107 | 0.1072 | 0.1165 | 0.8028 | 0.682 |
| F3_COALITION_HYPER | A | 30 | 24/24 | 0.862–1.000 | 0 | 0.07928 | 0.08075 | 0.09644 | 0.8665 | 0.7828 |
| F3_COALITION_HYPER | B | 10 | 16/24 | 0.467–0.820 | 8 | 3.667 | 2.857 | 5.335 | 0.07782 | 0.05451 |
| F3_COALITION_HYPER | B | 30 | 17/24 | 0.508–0.851 | 7 | 3.65 | 3.112 | 11.22 | 0.1079 | 0.08509 |
| F3_COALITION_HYPER | C | 10 | 24/24 | 0.862–1.000 | 0 | 0.05781 | 0.07504 | 0.1277 | 0.9086 | 0.7035 |
| F3_COALITION_HYPER | C | 30 | 24/24 | 0.862–1.000 | 0 | 0.08541 | 0.09302 | 0.1054 | 0.9861 | 0.8709 |
| F3_COALITION_HYPER | D | 10 | 24/24 | 0.862–1.000 | 0 | 0.1388 | 0.1418 | 0.1361 | 0.8921 | 0.7185 |
| F3_COALITION_HYPER | D | 30 | 24/24 | 0.862–1.000 | 0 | 0.1329 | 0.134 | 0.1343 | 0.9792 | 0.8627 |
| F4_COUPLED_SEPARATOR | A | 10 | 24/24 | 0.862–1.000 | 0 | 0.137 | 0.1379 | 0.1291 | 0.9289 | 0.8423 |
| F4_COUPLED_SEPARATOR | A | 30 | 24/24 | 0.862–1.000 | 0 | 0.1066 | 0.107 | 0.1127 | 0.9919 | 0.9242 |
| F4_COUPLED_SEPARATOR | B | 10 | 24/24 | 0.862–1.000 | 0 | 1.651 | 1.652 | 1.766 | 0.5868 | 0.4515 |
| F4_COUPLED_SEPARATOR | B | 30 | 24/24 | 0.862–1.000 | 0 | 1.653 | 1.662 | 1.767 | 0.6784 | 0.5764 |
| F4_COUPLED_SEPARATOR | C | 10 | 24/24 | 0.862–1.000 | 0 | 0.09219 | 0.1008 | 0.1174 | 0.9428 | 0.8581 |
| F4_COUPLED_SEPARATOR | C | 30 | 24/24 | 0.862–1.000 | 0 | 0.1389 | 0.1397 | 0.1689 | 0.9984 | 0.9284 |
| F4_COUPLED_SEPARATOR | D | 10 | 24/24 | 0.862–1.000 | 0 | 0.1136 | 0.125 | 0.1375 | 0.9353 | 0.8465 |
| F4_COUPLED_SEPARATOR | D | 30 | 24/24 | 0.862–1.000 | 0 | 0.1487 | 0.1508 | 0.1643 | 0.9879 | 0.922 |
| all | A | 10 | 96/96 | 0.962–1.000 | 0 | 0.1124 | 0.1124 | 0.1206 | 0.9086 | 0.8367 |
| all | A | 30 | 96/96 | 0.962–1.000 | 0 | 0.1024 | 0.1035 | 0.1164 | 0.9431 | 0.8959 |
| all | B | 10 | 64/96 | 0.568–0.753 | 32 | 1.951 | 1.652 | 4.572 | 0.4058 | 0.3342 |
| all | B | 30 | 65/96 | 0.578–0.762 | 31 | 1.971 | 1.667 | 11.05 | 0.4403 | 0.3964 |
| all | C | 10 | 96/96 | 0.962–1.000 | 0 | 0.09227 | 0.1007 | 0.1253 | 0.9587 | 0.8595 |
| all | C | 30 | 96/96 | 0.962–1.000 | 0 | 0.1029 | 0.1039 | 0.1308 | 0.996 | 0.938 |
| all | D | 10 | 96/96 | 0.962–1.000 | 0 | 0.1136 | 0.1178 | 0.1354 | 0.9535 | 0.8635 |
| all | D | 30 | 96/96 | 0.962–1.000 | 0 | 0.1354 | 0.1357 | 0.1422 | 0.9916 | 0.9356 |

### Measured energy coverage

Energy comes from the cumulative SYS rail over retained meter windows that meet the study's boundary checks. Joules per verified witness uses only the credited witnesses in covered trials. The CSV retains counts for unmeasured trials and their reasons.

[Energy coverage and exclusions](mission_lab/runs/20261129T090436Z-3d7f4c27/gate3-energy-coverage.csv)

| Tier | Budget s | Arm | Covered / trials | Credited witnesses | Total J | J / verified witness |
| --- | --- | --- | --- | --- | --- | --- |
| all | — | all | 578/768 | 5329 | 1.725e+05 | 32.37 |
| medium | 10 | A | 3/32 | 8 | 36.45 | 4.557 |
| medium | 10 | B | 32/32 | 55 | 3826 | 69.56 |
| medium | 10 | C | 7/32 | 31 | 144.7 | 4.667 |
| medium | 10 | D | 6/32 | 26 | 107.1 | 4.12 |
| medium | 10 | all | 48/128 | 120 | 4114 | 34.28 |
| medium | 30 | A | 5/32 | 18 | 95.91 | 5.328 |
| medium | 30 | B | 32/32 | 72 | 1.278e+04 | 177.5 |
| medium | 30 | C | 9/32 | 43 | 161 | 3.745 |
| medium | 30 | D | 4/32 | 18 | 46.8 | 2.6 |
| medium | 30 | all | 50/128 | 151 | 1.309e+04 | 86.67 |
| hard | 10 | A | 29/32 | 255 | 4327 | 16.97 |
| hard | 10 | B | 32/32 | 48 | 4219 | 87.89 |
| hard | 10 | C | 28/32 | 271 | 4445 | 16.4 |
| hard | 10 | D | 28/32 | 278 | 4287 | 15.42 |
| hard | 10 | all | 117/128 | 852 | 1.728e+04 | 20.28 |
| hard | 30 | A | 29/32 | 283 | 4305 | 15.21 |
| hard | 30 | B | 32/32 | 68 | 1.145e+04 | 168.4 |
| hard | 30 | C | 26/32 | 250 | 4106 | 16.43 |
| hard | 30 | D | 29/32 | 284 | 4582 | 16.13 |
| hard | 30 | all | 116/128 | 885 | 2.444e+04 | 27.62 |
| frontier | 10 | A | 32/32 | 473 | 8905 | 18.83 |
| frontier | 10 | B | 32/32 | 37 | 4256 | 115 |
| frontier | 10 | C | 28/32 | 426 | 8205 | 19.26 |
| frontier | 10 | D | 32/32 | 505 | 9454 | 18.72 |
| frontier | 10 | all | 124/128 | 1441 | 3.082e+04 | 21.39 |
| frontier | 30 | A | 30/32 | 640 | 2.211e+04 | 34.55 |
| frontier | 30 | B | 31/32 | 49 | 1.136e+04 | 231.9 |
| frontier | 30 | C | 30/32 | 619 | 2.601e+04 | 42.02 |
| frontier | 30 | D | 32/32 | 572 | 2.326e+04 | 40.67 |
| frontier | 30 | all | 123/128 | 1880 | 8.275e+04 | 44.02 |
| frontier_full_duration | 10 | A | 32/32 | 473 | 8905 | 18.83 |
| frontier_full_duration | 10 | B | 32/32 | 37 | 4256 | 115 |
| frontier_full_duration | 10 | C | 28/32 | 426 | 8205 | 19.26 |
| frontier_full_duration | 10 | D | 32/32 | 505 | 9454 | 18.72 |
| frontier_full_duration | 10 | all | 124/128 | 1441 | 3.082e+04 | 21.39 |
| frontier_full_duration | 30 | A | 29/30 | 624 | 2.151e+04 | 34.47 |
| frontier_full_duration | 30 | B | 31/32 | 49 | 1.136e+04 | 231.9 |
| frontier_full_duration | 30 | C | 28/29 | 581 | 2.446e+04 | 42.1 |
| frontier_full_duration | 30 | D | 30/30 | 547 | 2.208e+04 | 40.37 |
| frontier_full_duration | 30 | all | 118/121 | 1801 | 7.941e+04 | 44.09 |

### Clock, thermal, and rail observations

Per-core PDH clock observations were available in 768 trials for cluster 0 and 768 for cluster 1. ACPI zone temperatures were observed in 768 trials. 0 trials reported nonzero zone throttle reasons.
The per-trial table retains frequency ranges and medians, processor performance, thermal limits, and rail refresh counts from snapshots observed within the native work interval.

[Per-trial clock, thermal, and rail observations](mission_lab/runs/20261129T090436Z-3d7f4c27/gate3-telemetry.csv)

| Active-window observation | Minimum | Maximum |
| --- | --- | --- |
| Cluster 0 actual MHz | 1657 | 3296 |
| Cluster 1 actual MHz | 480.4 | 5195 |
| Processor performance % | 49.61 | 103.8 |
| Per-trial ACPI zone peak °C | 44.05 | 79.25 |

| Preflight rail | Availability | Δ pWh | Δ meter ms | Active trials with fresh intervals | Used in energy totals |
| --- | --- | --- | --- | --- | --- |
| CPU_CLUSTER_0 | available | 942866347 | 2017 | 619 | no |
| CPU_CLUSTER_1 | available | 214321136 | 2017 | 611 | no |
| PSU_USB | available | 6771787267 | 2017 | 619 | no |
| SYS | available | 6704625617 | 2017 | 619 | yes |
| USBC_TOTAL | stale_or_zero | 0 | 2017 | 0 | no |
| _Total | stale_or_zero | 14633600368 | 0 | 0 | no |

### Paired CPU-only wins

CPU-only won 175 final-cost comparisons and 420 TTFF comparisons. Each row below records a CPU win on at least one measure.

[All 576 comparisons](mission_lab/runs/20261129T090436Z-3d7f4c27/gate3-comparisons.csv) · [CPU-only wins](mission_lab/runs/20261129T090436Z-3d7f4c27/gate3-cpu-only-wins.csv)

| Case | Tier | Budget s | Peer | CPU cost | Peer cost | Cost result | CPU TTFF s | Peer TTFF s | TTFF result |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| f1-frontier-01 | frontier | 10 | B | 36 | — | CPU verified, peer no witness | 0.1032 | — | CPU verified, peer no witness |
| f1-frontier-01 | frontier | 10 | C | 36 | 39 | CPU ahead | 0.1032 | 0.2367 | CPU ahead |
| f1-frontier-01 | frontier | 10 | D | 36 | 39 | CPU ahead | 0.1032 | 0.1676 | CPU ahead |
| f1-frontier-01 | frontier | 30 | B | 36 | — | CPU verified, peer no witness | 0.04798 | — | CPU verified, peer no witness |
| f1-frontier-01 | frontier | 30 | C | 36 | 35 | Peer ahead | 0.04798 | 0.1393 | CPU ahead |
| f1-frontier-01 | frontier | 30 | D | 36 | 35 | Peer ahead | 0.04798 | 0.1354 | CPU ahead |
| f1-frontier-02 | frontier | 10 | B | 34 | — | CPU verified, peer no witness | 0.1124 | — | CPU verified, peer no witness |
| f1-frontier-02 | frontier | 10 | C | 34 | 33 | Peer ahead | 0.1124 | 0.1773 | CPU ahead |
| f1-frontier-02 | frontier | 30 | B | 30 | — | CPU verified, peer no witness | 0.5164 | — | CPU verified, peer no witness |
| f1-frontier-03 | frontier | 10 | B | 42 | — | CPU verified, peer no witness | 0.03747 | — | CPU verified, peer no witness |
| f1-frontier-03 | frontier | 10 | C | 42 | 42 | Tie | 0.03747 | 0.3013 | CPU ahead |
| f1-frontier-03 | frontier | 10 | D | 42 | 42 | Tie | 0.03747 | 0.04214 | CPU ahead |
| f1-frontier-03 | frontier | 30 | B | 39 | — | CPU verified, peer no witness | 0.1021 | — | CPU verified, peer no witness |
| f1-frontier-03 | frontier | 30 | C | 39 | 39 | Tie | 0.1021 | 0.1065 | CPU ahead |
| f1-frontier-03 | frontier | 30 | D | 39 | 39 | Tie | 0.1021 | 0.1682 | CPU ahead |
| f1-frontier-04 | frontier | 10 | B | 16028 | — | CPU verified, peer no witness | 0.03501 | — | CPU verified, peer no witness |
| f1-frontier-04 | frontier | 10 | C | 16028 | 16030 | CPU ahead | 0.03501 | 0.03762 | CPU ahead |
| f1-frontier-04 | frontier | 10 | D | 16028 | 16027 | Peer ahead | 0.03501 | 0.03854 | CPU ahead |
| f1-frontier-04 | frontier | 30 | B | 16027 | — | CPU verified, peer no witness | 0.1491 | — | CPU verified, peer no witness |
| f1-frontier-04 | frontier | 30 | C | 16027 | 16027 | Tie | 0.1491 | 0.3018 | CPU ahead |
| f1-frontier-05 | frontier | 10 | B | 19030 | — | CPU verified, peer no witness | 0.02522 | — | CPU verified, peer no witness |
| f1-frontier-05 | frontier | 10 | C | 19030 | 19030 | Tie | 0.02522 | 0.03957 | CPU ahead |
| f1-frontier-05 | frontier | 10 | D | 19030 | 19030 | Tie | 0.02522 | 0.03179 | CPU ahead |
| f1-frontier-05 | frontier | 30 | B | 19027 | — | CPU verified, peer no witness | 0.03959 | — | CPU verified, peer no witness |
| f1-frontier-05 | frontier | 30 | D | 19027 | 19027 | Tie | 0.03959 | 0.179 | CPU ahead |
| f1-frontier-06 | frontier | 10 | B | 18037 | — | CPU verified, peer no witness | 0.1651 | — | CPU verified, peer no witness |
| f1-frontier-06 | frontier | 10 | C | 18037 | 17032 | Peer ahead | 0.1651 | 0.2757 | CPU ahead |
| f1-frontier-06 | frontier | 30 | B | 17029 | — | CPU verified, peer no witness | 0.5903 | — | CPU verified, peer no witness |
| f1-frontier-07 | frontier | 10 | B | 15000022 | — | CPU verified, peer no witness | 0.1122 | — | CPU verified, peer no witness |
| f1-frontier-07 | frontier | 10 | C | 15000022 | 15000022 | Tie | 0.1122 | 0.2349 | CPU ahead |
| f1-frontier-07 | frontier | 30 | B | 15000022 | — | CPU verified, peer no witness | 0.1463 | — | CPU verified, peer no witness |
| f1-frontier-07 | frontier | 30 | D | 15000022 | 15000022 | Tie | 0.1463 | 0.2404 | CPU ahead |
| f1-frontier-08 | frontier | 10 | B | 13000032 | — | CPU verified, peer no witness | 0.0273 | — | CPU verified, peer no witness |
| f1-frontier-08 | frontier | 10 | C | 13000032 | 14000032 | CPU ahead | 0.0273 | 0.2671 | CPU ahead |
| f1-frontier-08 | frontier | 10 | D | 13000032 | 13000032 | Tie | 0.0273 | 0.06066 | CPU ahead |
| f1-frontier-08 | frontier | 30 | B | 13000031 | — | CPU verified, peer no witness | 0.04305 | — | CPU verified, peer no witness |
| f1-frontier-08 | frontier | 30 | C | 13000031 | 13000031 | Tie | 0.04305 | 0.2064 | CPU ahead |
| f1-frontier-08 | frontier | 30 | D | 13000031 | 13000031 | Tie | 0.04305 | 0.3974 | CPU ahead |
| f1-hard-01 | hard | 10 | B | 32 | — | CPU verified, peer no witness | 0.1738 | — | CPU verified, peer no witness |
| f1-hard-01 | hard | 10 | D | 32 | 32 | Tie | 0.1738 | 0.3897 | CPU ahead |
| f1-hard-01 | hard | 30 | B | 32 | — | CPU verified, peer no witness | 0.143 | — | CPU verified, peer no witness |
| f1-hard-01 | hard | 30 | C | 32 | 32 | Tie | 0.143 | 0.3005 | CPU ahead |
| f1-hard-02 | hard | 10 | B | 28 | — | CPU verified, peer no witness | 0.207 | — | CPU verified, peer no witness |
| f1-hard-02 | hard | 30 | B | 28 | — | CPU verified, peer no witness | 0.07968 | — | CPU verified, peer no witness |
| f1-hard-02 | hard | 30 | C | 28 | 28 | Tie | 0.07968 | 0.2389 | CPU ahead |
| f1-hard-02 | hard | 30 | D | 28 | 28 | Tie | 0.07968 | 0.136 | CPU ahead |
| f1-hard-03 | hard | 10 | B | 30 | — | CPU verified, peer no witness | 0.2687 | — | CPU verified, peer no witness |
| f1-hard-03 | hard | 30 | B | 30 | — | CPU verified, peer no witness | 0.2068 | — | CPU verified, peer no witness |
| f1-hard-04 | hard | 10 | B | 15026 | — | CPU verified, peer no witness | 0.2384 | — | CPU verified, peer no witness |
| f1-hard-04 | hard | 30 | B | 15026 | — | CPU verified, peer no witness | 0.03483 | — | CPU verified, peer no witness |
| f1-hard-04 | hard | 30 | C | 15026 | 15026 | Tie | 0.03483 | 0.04077 | CPU ahead |
| f1-hard-04 | hard | 30 | D | 15026 | 15026 | Tie | 0.03483 | 0.04412 | CPU ahead |
| f1-hard-05 | hard | 10 | B | 13028 | — | CPU verified, peer no witness | 0.08252 | — | CPU verified, peer no witness |
| f1-hard-05 | hard | 10 | C | 13028 | 13028 | Tie | 0.08252 | 0.111 | CPU ahead |
| f1-hard-05 | hard | 10 | D | 13028 | 13028 | Tie | 0.08252 | 0.21 | CPU ahead |
| f1-hard-05 | hard | 30 | B | 13028 | — | CPU verified, peer no witness | 0.02944 | — | CPU verified, peer no witness |
| f1-hard-05 | hard | 30 | C | 13028 | 13028 | Tie | 0.02944 | 0.04196 | CPU ahead |
| f1-hard-05 | hard | 30 | D | 13028 | 13028 | Tie | 0.02944 | 0.06169 | CPU ahead |
| f1-hard-06 | hard | 10 | B | 11000026 | — | CPU verified, peer no witness | 0.03806 | — | CPU verified, peer no witness |
| f1-hard-06 | hard | 10 | C | 11000026 | 11000026 | Tie | 0.03806 | 0.141 | CPU ahead |
| f1-hard-06 | hard | 10 | D | 11000026 | 11000026 | Tie | 0.03806 | 0.1045 | CPU ahead |
| f1-hard-06 | hard | 30 | B | 11000026 | — | CPU verified, peer no witness | 0.03321 | — | CPU verified, peer no witness |
| f1-hard-06 | hard | 30 | C | 11000026 | 11000026 | Tie | 0.03321 | 0.03661 | CPU ahead |
| f1-hard-07 | hard | 10 | B | 13000023 | — | CPU verified, peer no witness | 0.03534 | — | CPU verified, peer no witness |
| f1-hard-07 | hard | 10 | C | 13000023 | 13000023 | Tie | 0.03534 | 0.03569 | CPU ahead |
| f1-hard-07 | hard | 10 | D | 13000023 | 13000023 | Tie | 0.03534 | 0.1473 | CPU ahead |
| f1-hard-07 | hard | 30 | B | 13000023 | — | CPU verified, peer no witness | 0.3099 | — | CPU verified, peer no witness |
| f1-hard-08 | hard | 10 | B | 14000031 | — | CPU verified, peer no witness | 0.1703 | — | CPU verified, peer no witness |
| f1-hard-08 | hard | 30 | B | 14000031 | — | CPU verified, peer no witness | 0.03066 | — | CPU verified, peer no witness |
| f1-hard-08 | hard | 30 | C | 14000031 | 14000031 | Tie | 0.03066 | 0.2348 | CPU ahead |
| f1-hard-08 | hard | 30 | D | 14000031 | 14000031 | Tie | 0.03066 | 0.2066 | CPU ahead |
| f1-medium-01 | medium | 10 | B | 28 | — | CPU verified, peer no witness | 0.2345 | — | CPU verified, peer no witness |
| f1-medium-01 | medium | 30 | B | 28 | — | CPU verified, peer no witness | 0.3988 | — | CPU verified, peer no witness |
| f1-medium-02 | medium | 10 | B | 19 | — | CPU verified, peer no witness | 0.2061 | — | CPU verified, peer no witness |
| f1-medium-02 | medium | 10 | D | 19 | 19 | Tie | 0.2061 | 0.2141 | CPU ahead |
| f1-medium-02 | medium | 30 | B | 19 | — | CPU verified, peer no witness | 0.03068 | — | CPU verified, peer no witness |
| f1-medium-02 | medium | 30 | C | 19 | 19 | Tie | 0.03068 | 0.03988 | CPU ahead |
| f1-medium-02 | medium | 30 | D | 19 | 19 | Tie | 0.03068 | 0.1072 | CPU ahead |
| f1-medium-03 | medium | 10 | B | 9019 | — | CPU verified, peer no witness | 0.1447 | — | CPU verified, peer no witness |
| f1-medium-03 | medium | 30 | B | 9019 | — | CPU verified, peer no witness | 0.03528 | — | CPU verified, peer no witness |
| f1-medium-03 | medium | 30 | D | 9019 | 9019 | Tie | 0.03528 | 0.03672 | CPU ahead |
| f1-medium-04 | medium | 10 | B | 12016 | — | CPU verified, peer no witness | 0.1866 | — | CPU verified, peer no witness |
| f1-medium-04 | medium | 10 | C | 12016 | 12016 | Tie | 0.1866 | 0.2393 | CPU ahead |
| f1-medium-04 | medium | 10 | D | 12016 | 12016 | Tie | 0.1866 | 0.3058 | CPU ahead |
| f1-medium-04 | medium | 30 | B | 12016 | — | CPU verified, peer no witness | 0.04462 | — | CPU verified, peer no witness |
| f1-medium-04 | medium | 30 | C | 12016 | 12016 | Tie | 0.04462 | 0.05241 | CPU ahead |
| f1-medium-04 | medium | 30 | D | 12016 | 12016 | Tie | 0.04462 | 0.04936 | CPU ahead |
| f1-medium-05 | medium | 10 | B | 10022 | — | CPU verified, peer no witness | 0.07304 | — | CPU verified, peer no witness |
| f1-medium-05 | medium | 10 | C | 10022 | 10022 | Tie | 0.07304 | 0.3989 | CPU ahead |
| f1-medium-05 | medium | 10 | D | 10022 | 10022 | Tie | 0.07304 | 0.2812 | CPU ahead |
| f1-medium-05 | medium | 30 | B | 10022 | — | CPU verified, peer no witness | 0.0359 | — | CPU verified, peer no witness |
| f1-medium-05 | medium | 30 | C | 10022 | 10022 | Tie | 0.0359 | 0.432 | CPU ahead |
| f1-medium-06 | medium | 10 | B | 12000021 | — | CPU verified, peer no witness | 0.2067 | — | CPU verified, peer no witness |
| f1-medium-06 | medium | 30 | B | 12000021 | — | CPU verified, peer no witness | 0.02966 | — | CPU verified, peer no witness |
| f1-medium-06 | medium | 30 | C | 12000021 | 12000021 | Tie | 0.02966 | 0.1755 | CPU ahead |
| f1-medium-06 | medium | 30 | D | 12000021 | 12000021 | Tie | 0.02966 | 0.04061 | CPU ahead |
| f1-medium-07 | medium | 10 | B | 11000013 | — | CPU verified, peer no witness | 0.02883 | — | CPU verified, peer no witness |
| f1-medium-07 | medium | 10 | C | 11000013 | 11000013 | Tie | 0.02883 | 0.05173 | CPU ahead |
| f1-medium-07 | medium | 10 | D | 11000013 | 11000013 | Tie | 0.02883 | 0.03629 | CPU ahead |
| f1-medium-07 | medium | 30 | B | 11000013 | — | CPU verified, peer no witness | 0.0373 | — | CPU verified, peer no witness |
| f1-medium-07 | medium | 30 | C | 11000013 | 11000013 | Tie | 0.0373 | 0.07255 | CPU ahead |
| f1-medium-07 | medium | 30 | D | 11000013 | 11000013 | Tie | 0.0373 | 0.1065 | CPU ahead |
| f1-medium-08 | medium | 10 | B | 6000024 | — | CPU verified, peer no witness | 0.06592 | — | CPU verified, peer no witness |
| f1-medium-08 | medium | 10 | C | 6000024 | 6000024 | Tie | 0.06592 | 0.0751 | CPU ahead |
| f1-medium-08 | medium | 10 | D | 6000024 | 6000024 | Tie | 0.06592 | 0.1782 | CPU ahead |
| f1-medium-08 | medium | 30 | B | 6000024 | — | CPU verified, peer no witness | 0.07302 | — | CPU verified, peer no witness |
| f1-medium-08 | medium | 30 | C | 6000024 | 6000024 | Tie | 0.07302 | 0.1277 | CPU ahead |
| f2-frontier-01 | frontier | 10 | B | 82 | 68 | Peer ahead | 0.08356 | 1.719 | CPU ahead |
| f2-frontier-01 | frontier | 10 | D | 82 | 69 | Peer ahead | 0.08356 | 0.305 | CPU ahead |
| f2-frontier-01 | frontier | 30 | B | 82 | 68 | Peer ahead | 0.04082 | 1.723 | CPU ahead |
| f2-frontier-01 | frontier | 30 | C | 82 | 68 | Peer ahead | 0.04082 | 0.05755 | CPU ahead |
| f2-frontier-01 | frontier | 30 | D | 82 | 68 | Peer ahead | 0.04082 | 0.05399 | CPU ahead |
| f2-frontier-02 | frontier | 10 | B | 84 | 71 | Peer ahead | 0.112 | 1.655 | CPU ahead |
| f2-frontier-02 | frontier | 10 | D | 84 | 72 | Peer ahead | 0.112 | 0.2081 | CPU ahead |
| f2-frontier-02 | frontier | 30 | B | 84 | 71 | Peer ahead | 0.2394 | 1.667 | CPU ahead |
| f2-frontier-03 | frontier | 10 | B | 38051 | 25066 | Peer ahead | 0.07268 | 1.79 | CPU ahead |
| f2-frontier-03 | frontier | 10 | C | 38051 | 25066 | Peer ahead | 0.07268 | 0.1808 | CPU ahead |
| f2-frontier-03 | frontier | 10 | D | 38051 | 25066 | Peer ahead | 0.07268 | 0.1375 | CPU ahead |
| f2-frontier-03 | frontier | 30 | B | 38051 | 24074 | Peer ahead | 0.107 | 1.856 | CPU ahead |
| f2-frontier-03 | frontier | 30 | D | 38051 | 24074 | Peer ahead | 0.107 | 0.4196 | CPU ahead |
| f2-frontier-04 | frontier | 10 | B | 36061 | 25066 | Peer ahead | 0.04668 | 1.811 | CPU ahead |
| f2-frontier-04 | frontier | 10 | C | 36061 | 23064 | Peer ahead | 0.04668 | 0.05692 | CPU ahead |
| f2-frontier-04 | frontier | 10 | D | 36061 | 23065 | Peer ahead | 0.04668 | 0.04678 | CPU ahead |
| f2-frontier-04 | frontier | 30 | B | 34056 | 24066 | Peer ahead | 0.04786 | 1.856 | CPU ahead |
| f2-frontier-04 | frontier | 30 | C | 34056 | 23063 | Peer ahead | 0.04786 | 0.2328 | CPU ahead |
| f2-frontier-04 | frontier | 30 | D | 34056 | 23063 | Peer ahead | 0.04786 | 0.3362 | CPU ahead |
| f2-frontier-05 | frontier | 10 | B | 43053 | 34059 | Peer ahead | 0.08726 | 1.76 | CPU ahead |
| f2-frontier-05 | frontier | 10 | C | 43053 | 34059 | Peer ahead | 0.08726 | 0.1441 | CPU ahead |
| f2-frontier-05 | frontier | 10 | D | 43053 | 34059 | Peer ahead | 0.08726 | 0.3286 | CPU ahead |
| f2-frontier-05 | frontier | 30 | B | 43046 | 34059 | Peer ahead | 0.1172 | 1.805 | CPU ahead |
| f2-frontier-05 | frontier | 30 | D | 43046 | 34059 | Peer ahead | 0.1172 | 0.1778 | CPU ahead |
| f2-frontier-06 | frontier | 10 | B | 37000052 | 28000069 | Peer ahead | 0.1124 | 1.947 | CPU ahead |
| f2-frontier-06 | frontier | 10 | C | 37000052 | 28000069 | Peer ahead | 0.1124 | 0.1753 | CPU ahead |
| f2-frontier-06 | frontier | 10 | D | 37000052 | 28000069 | Peer ahead | 0.1124 | 0.2509 | CPU ahead |
| f2-frontier-06 | frontier | 30 | B | 37000052 | 28000069 | Peer ahead | 0.2438 | 1.94 | CPU ahead |
| f2-frontier-07 | frontier | 10 | B | 41000050 | 32000064 | Peer ahead | 0.1042 | 1.982 | CPU ahead |
| f2-frontier-07 | frontier | 10 | C | 41000050 | 32000064 | Peer ahead | 0.1042 | 0.2682 | CPU ahead |
| f2-frontier-07 | frontier | 30 | B | 41000050 | 32000064 | Peer ahead | 0.03421 | 1.991 | CPU ahead |
| f2-frontier-07 | frontier | 30 | C | 41000050 | 32000064 | Peer ahead | 0.03421 | 0.04217 | CPU ahead |
| f2-frontier-07 | frontier | 30 | D | 41000050 | 32000064 | Peer ahead | 0.03421 | 0.06526 | CPU ahead |
| f2-frontier-08 | frontier | 10 | B | 41000052 | 27000073 | Peer ahead | 0.03005 | 1.93 | CPU ahead |
| f2-frontier-08 | frontier | 10 | C | 41000052 | 27000073 | Peer ahead | 0.03005 | 0.1436 | CPU ahead |
| f2-frontier-08 | frontier | 10 | D | 41000052 | 27000073 | Peer ahead | 0.03005 | 0.122 | CPU ahead |
| f2-frontier-08 | frontier | 30 | B | 42000055 | 27000073 | Peer ahead | 0.2013 | 1.995 | CPU ahead |
| f2-frontier-08 | frontier | 30 | D | 42000055 | 27000073 | Peer ahead | 0.2013 | 0.2124 | CPU ahead |
| f2-hard-01 | hard | 10 | B | 22 | 23 | CPU ahead | 0.1978 | 0.8191 | CPU ahead |
| f2-hard-01 | hard | 10 | C | 22 | 22 | Tie | 0.1978 | 0.2746 | CPU ahead |
| f2-hard-01 | hard | 10 | D | 22 | 22 | Tie | 0.1978 | 0.2689 | CPU ahead |
| f2-hard-01 | hard | 30 | B | 22 | 22 | Tie | 0.0248 | 0.7633 | CPU ahead |
| f2-hard-01 | hard | 30 | C | 22 | 22 | Tie | 0.0248 | 0.1001 | CPU ahead |
| f2-hard-01 | hard | 30 | D | 22 | 22 | Tie | 0.0248 | 0.174 | CPU ahead |
| f2-hard-02 | hard | 10 | B | 24 | 24 | Tie | 0.2072 | 0.823 | CPU ahead |
| f2-hard-02 | hard | 30 | B | 24 | 24 | Tie | 0.142 | 0.8538 | CPU ahead |
| f2-hard-02 | hard | 30 | C | 24 | 24 | Tie | 0.142 | 0.2437 | CPU ahead |
| f2-hard-03 | hard | 10 | B | 25 | 26 | CPU ahead | 0.1773 | 0.8058 | CPU ahead |
| f2-hard-03 | hard | 30 | B | 25 | 26 | CPU ahead | 0.1176 | 0.8813 | CPU ahead |
| f2-hard-03 | hard | 30 | C | 25 | 25 | Tie | 0.1176 | 0.1399 | CPU ahead |
| f2-hard-03 | hard | 30 | D | 25 | 25 | Tie | 0.1176 | 0.2493 | CPU ahead |
| f2-hard-04 | hard | 10 | B | 12023 | 14029 | CPU ahead | 0.2039 | 1.025 | CPU ahead |
| f2-hard-04 | hard | 30 | B | 12023 | 14028 | CPU ahead | 0.1353 | 1.055 | CPU ahead |
| f2-hard-04 | hard | 30 | C | 12023 | 12023 | Tie | 0.1353 | 0.2481 | CPU ahead |
| f2-hard-04 | hard | 30 | D | 12023 | 12023 | Tie | 0.1353 | 0.1385 | CPU ahead |
| f2-hard-05 | hard | 10 | B | 13024 | 13028 | CPU ahead | 0.1464 | 1.039 | CPU ahead |
| f2-hard-05 | hard | 30 | B | 13024 | 13028 | CPU ahead | 0.2952 | 1.066 | CPU ahead |
| f2-hard-06 | hard | 10 | B | 12017 | 13017 | CPU ahead | 0.1736 | 0.8689 | CPU ahead |
| f2-hard-06 | hard | 30 | B | 12017 | 13015 | CPU ahead | 0.1362 | 0.9156 | CPU ahead |
| f2-hard-06 | hard | 30 | C | 12017 | 12017 | Tie | 0.1362 | 0.2679 | CPU ahead |
| f2-hard-06 | hard | 30 | D | 12017 | 12017 | Tie | 0.1362 | 0.2623 | CPU ahead |
| f2-hard-07 | hard | 10 | B | 11000037 | 14000038 | CPU ahead | 0.1126 | 1.334 | CPU ahead |
| f2-hard-07 | hard | 10 | D | 11000037 | 11000037 | Tie | 0.1126 | 0.2127 | CPU ahead |
| f2-hard-07 | hard | 30 | B | 11000037 | 13000039 | CPU ahead | 0.1512 | 1.318 | CPU ahead |
| f2-hard-08 | hard | 10 | B | 8000022 | 8000026 | CPU ahead | 0.05753 | 0.9928 | CPU ahead |
| f2-hard-08 | hard | 10 | C | 8000022 | 8000022 | Tie | 0.05753 | 0.2671 | CPU ahead |
| f2-hard-08 | hard | 30 | B | 8000022 | 8000026 | CPU ahead | 0.07454 | 1.003 | CPU ahead |
| f2-hard-08 | hard | 30 | C | 8000022 | 8000022 | Tie | 0.07454 | 0.07932 | CPU ahead |
| f2-hard-08 | hard | 30 | D | 8000022 | 8000022 | Tie | 0.07454 | 0.1066 | CPU ahead |
| f2-medium-01 | medium | 10 | B | 17 | 17 | Tie | 0.02548 | 0.6917 | CPU ahead |
| f2-medium-01 | medium | 10 | C | 17 | 17 | Tie | 0.02548 | 0.06966 | CPU ahead |
| f2-medium-01 | medium | 10 | D | 17 | 17 | Tie | 0.02548 | 0.03711 | CPU ahead |
| f2-medium-01 | medium | 30 | B | 17 | 17 | Tie | 0.1101 | 0.6936 | CPU ahead |
| f2-medium-01 | medium | 30 | C | 17 | 17 | Tie | 0.1101 | 0.2921 | CPU ahead |
| f2-medium-02 | medium | 10 | B | 16 | 17 | CPU ahead | 0.03017 | 0.629 | CPU ahead |
| f2-medium-02 | medium | 10 | C | 16 | 16 | Tie | 0.03017 | 0.03931 | CPU ahead |
| f2-medium-02 | medium | 10 | D | 16 | 16 | Tie | 0.03017 | 0.3416 | CPU ahead |
| f2-medium-02 | medium | 30 | B | 16 | 16 | Tie | 0.1142 | 0.6277 | CPU ahead |
| f2-medium-02 | medium | 30 | C | 16 | 16 | Tie | 0.1142 | 0.1416 | CPU ahead |
| f2-medium-02 | medium | 30 | D | 16 | 16 | Tie | 0.1142 | 0.1439 | CPU ahead |
| f2-medium-03 | medium | 10 | B | 19 | 19 | Tie | 0.03973 | 0.7531 | CPU ahead |
| f2-medium-03 | medium | 10 | C | 19 | 19 | Tie | 0.03973 | 0.109 | CPU ahead |
| f2-medium-03 | medium | 30 | B | 19 | 19 | Tie | 0.03801 | 0.7067 | CPU ahead |
| f2-medium-03 | medium | 30 | C | 19 | 19 | Tie | 0.03801 | 0.05836 | CPU ahead |
| f2-medium-04 | medium | 10 | B | 5016 | 6020 | CPU ahead | 0.1188 | 0.7498 | CPU ahead |
| f2-medium-04 | medium | 10 | C | 5016 | 5016 | Tie | 0.1188 | 0.1705 | CPU ahead |
| f2-medium-04 | medium | 30 | B | 5016 | 5021 | CPU ahead | 0.03506 | 0.7919 | CPU ahead |
| f2-medium-04 | medium | 30 | D | 5016 | 5016 | Tie | 0.03506 | 0.04137 | CPU ahead |
| f2-medium-05 | medium | 10 | B | 9015 | 9021 | CPU ahead | 0.1041 | 0.7753 | CPU ahead |
| f2-medium-05 | medium | 10 | D | 9015 | 9015 | Tie | 0.1041 | 0.1643 | CPU ahead |
| f2-medium-05 | medium | 30 | B | 9015 | 9021 | CPU ahead | 0.04594 | 0.7992 | CPU ahead |
| f2-medium-05 | medium | 30 | D | 9015 | 9015 | Tie | 0.04594 | 0.04777 | CPU ahead |
| f2-medium-06 | medium | 10 | B | 6000021 | 7000020 | CPU ahead | 0.1201 | 0.8355 | CPU ahead |
| f2-medium-06 | medium | 10 | C | 6000021 | 6000021 | Tie | 0.1201 | 0.1435 | CPU ahead |
| f2-medium-06 | medium | 10 | D | 6000021 | 6000021 | Tie | 0.1201 | 0.3777 | CPU ahead |
| f2-medium-06 | medium | 30 | B | 6000021 | 7000020 | CPU ahead | 0.2362 | 0.8233 | CPU ahead |
| f2-medium-07 | medium | 10 | B | 7000017 | 7000020 | CPU ahead | 0.1362 | 0.8884 | CPU ahead |
| f2-medium-07 | medium | 30 | B | 7000017 | 7000019 | CPU ahead | 0.111 | 0.8545 | CPU ahead |
| f2-medium-07 | medium | 30 | D | 7000017 | 7000017 | Tie | 0.111 | 0.2757 | CPU ahead |
| f2-medium-08 | medium | 10 | B | 7000017 | 7000018 | CPU ahead | 0.2071 | 0.8397 | CPU ahead |
| f2-medium-08 | medium | 30 | B | 7000017 | 7000018 | CPU ahead | 0.1708 | 0.8809 | CPU ahead |
| f3-frontier-01 | frontier | 10 | B | 16 | — | CPU verified, peer no witness | 0.1724 | — | CPU verified, peer no witness |
| f3-frontier-01 | frontier | 10 | C | 16 | 9 | Peer ahead | 0.1724 | 0.2085 | CPU ahead |
| f3-frontier-01 | frontier | 30 | B | 15 | — | CPU verified, peer no witness | 0.1024 | — | CPU verified, peer no witness |
| f3-frontier-02 | frontier | 10 | B | 12 | — | CPU verified, peer no witness | 0.02456 | — | CPU verified, peer no witness |
| f3-frontier-02 | frontier | 10 | C | 12 | 5 | Peer ahead | 0.02456 | 0.2747 | CPU ahead |
| f3-frontier-02 | frontier | 10 | D | 12 | 9 | Peer ahead | 0.02456 | 0.1374 | CPU ahead |
| f3-frontier-02 | frontier | 30 | B | 9 | 15 | CPU ahead | 0.1132 | 10.98 | CPU ahead |
| f3-frontier-02 | frontier | 30 | C | 9 | 5 | Peer ahead | 0.1132 | 0.1706 | CPU ahead |
| f3-frontier-02 | frontier | 30 | D | 9 | 5 | Peer ahead | 0.1132 | 0.1388 | CPU ahead |
| f3-frontier-03 | frontier | 10 | B | 9 | — | CPU verified, peer no witness | 0.02953 | — | CPU verified, peer no witness |
| f3-frontier-03 | frontier | 10 | C | 9 | 8 | Peer ahead | 0.02953 | 0.03005 | CPU ahead |
| f3-frontier-03 | frontier | 10 | D | 9 | 8 | Peer ahead | 0.02953 | 0.2251 | CPU ahead |
| f3-frontier-03 | frontier | 30 | B | 9 | — | CPU verified, peer no witness | 0.04142 | — | CPU verified, peer no witness |
| f3-frontier-04 | frontier | 10 | B | 4012 | — | CPU verified, peer no witness | 0.02503 | — | CPU verified, peer no witness |
| f3-frontier-04 | frontier | 10 | C | 4012 | 8 | Peer ahead | 0.02503 | 0.03224 | CPU ahead |
| f3-frontier-04 | frontier | 10 | D | 4012 | 8 | Peer ahead | 0.02503 | 0.07669 | CPU ahead |
| f3-frontier-04 | frontier | 30 | B | 4012 | — | CPU verified, peer no witness | 0.08222 | — | CPU verified, peer no witness |
| f3-frontier-04 | frontier | 30 | C | 4012 | 7 | Peer ahead | 0.08222 | 0.2688 | CPU ahead |
| f3-frontier-04 | frontier | 30 | D | 4012 | 7 | Peer ahead | 0.08222 | 0.2359 | CPU ahead |
| f3-frontier-05 | frontier | 10 | B | 3016 | — | CPU verified, peer no witness | 0.2113 | — | CPU verified, peer no witness |
| f3-frontier-05 | frontier | 10 | C | 3016 | 3007 | Peer ahead | 0.2113 | 0.3645 | CPU ahead |
| f3-frontier-05 | frontier | 10 | D | 3016 | 3009 | Peer ahead | 0.2113 | 0.3052 | CPU ahead |
| f3-frontier-05 | frontier | 30 | B | 3004 | — | CPU verified, peer no witness | 0.15 | — | CPU verified, peer no witness |
| f3-frontier-05 | frontier | 30 | D | 3004 | 2007 | Peer ahead | 0.15 | 0.2055 | CPU ahead |
| f3-frontier-06 | frontier | 10 | B | 3000008 | — | CPU verified, peer no witness | 0.03692 | — | CPU verified, peer no witness |
| f3-frontier-06 | frontier | 10 | C | 3000008 | 2000023 | Peer ahead | 0.03692 | 0.0406 | CPU ahead |
| f3-frontier-06 | frontier | 10 | D | 3000008 | 2000010 | Peer ahead | 0.03692 | 0.06029 | CPU ahead |
| f3-frontier-06 | frontier | 30 | B | 4 | — | CPU verified, peer no witness | 0.04568 | — | CPU verified, peer no witness |
| f3-frontier-06 | frontier | 30 | C | 4 | 4 | Tie | 0.04568 | 0.1672 | CPU ahead |
| f3-frontier-06 | frontier | 30 | D | 4 | 5 | CPU ahead | 0.04568 | 0.1828 | CPU ahead |
| f3-frontier-07 | frontier | 10 | B | 8000014 | — | CPU verified, peer no witness | 0.1695 | — | CPU verified, peer no witness |
| f3-frontier-07 | frontier | 30 | B | 4000007 | — | CPU verified, peer no witness | 0.02372 | — | CPU verified, peer no witness |
| f3-frontier-07 | frontier | 30 | C | 4000007 | 2000006 | Peer ahead | 0.02372 | 0.1006 | CPU ahead |
| f3-frontier-07 | frontier | 30 | D | 4000007 | 2000005 | Peer ahead | 0.02372 | 0.2026 | CPU ahead |
| f3-frontier-08 | frontier | 10 | B | 5000015 | — | CPU verified, peer no witness | 0.02731 | — | CPU verified, peer no witness |
| f3-frontier-08 | frontier | 10 | C | 5000015 | 2000011 | Peer ahead | 0.02731 | 0.2557 | CPU ahead |
| f3-frontier-08 | frontier | 10 | D | 5000015 | 2000010 | Peer ahead | 0.02731 | 0.1388 | CPU ahead |
| f3-frontier-08 | frontier | 30 | B | 4000010 | — | CPU verified, peer no witness | 0.1738 | — | CPU verified, peer no witness |
| f3-hard-01 | hard | 10 | B | 1 | 8 | CPU ahead | 0.03863 | 1.447 | CPU ahead |
| f3-hard-01 | hard | 10 | C | 1 | 1 | Tie | 0.03863 | 0.05781 | CPU ahead |
| f3-hard-01 | hard | 30 | B | 1 | 8 | CPU ahead | 0.1453 | 1.447 | CPU ahead |
| f3-hard-02 | hard | 10 | B | 0 | 14 | CPU ahead | 0.02639 | 5.517 | CPU ahead |
| f3-hard-02 | hard | 10 | C | 0 | 0 | Tie | 0.02639 | 0.2658 | CPU ahead |
| f3-hard-02 | hard | 10 | D | 0 | 0 | Tie | 0.02639 | 0.03509 | CPU ahead |
| f3-hard-02 | hard | 30 | B | 0 | 7 | CPU ahead | 0.1046 | 5.532 | CPU ahead |
| f3-hard-02 | hard | 30 | D | 0 | 0 | Tie | 0.1046 | 0.2562 | CPU ahead |
| f3-hard-03 | hard | 10 | B | 2 | 14011 | CPU ahead | 0.141 | 5.549 | CPU ahead |
| f3-hard-03 | hard | 10 | D | 2 | 2 | Tie | 0.141 | 0.167 | CPU ahead |
| f3-hard-03 | hard | 30 | B | 2 | 1016 | CPU ahead | 0.07928 | 5.557 | CPU ahead |
| f3-hard-03 | hard | 30 | D | 2 | 2 | Tie | 0.07928 | 0.1388 | CPU ahead |
| f3-hard-04 | hard | 10 | B | 0 | 16019 | CPU ahead | 0.03084 | 3.165 | CPU ahead |
| f3-hard-04 | hard | 10 | C | 0 | 0 | Tie | 0.03084 | 0.03123 | CPU ahead |
| f3-hard-04 | hard | 10 | D | 0 | 0 | Tie | 0.03084 | 0.03761 | CPU ahead |
| f3-hard-04 | hard | 30 | B | 0 | 7016 | CPU ahead | 0.0608 | 3.206 | CPU ahead |
| f3-hard-04 | hard | 30 | C | 0 | 0 | Tie | 0.0608 | 0.08541 | CPU ahead |
| f3-hard-04 | hard | 30 | D | 0 | 0 | Tie | 0.0608 | 0.2452 | CPU ahead |
| f3-hard-05 | hard | 10 | B | 1 | 5008 | CPU ahead | 0.03243 | 5.362 | CPU ahead |
| f3-hard-05 | hard | 10 | C | 1 | 1 | Tie | 0.03243 | 0.1709 | CPU ahead |
| f3-hard-05 | hard | 10 | D | 1 | 1 | Tie | 0.03243 | 0.1709 | CPU ahead |
| f3-hard-05 | hard | 30 | B | 1 | 2017 | CPU ahead | 0.03246 | 5.426 | CPU ahead |
| f3-hard-05 | hard | 30 | C | 1 | 1 | Tie | 0.03246 | 0.2134 | CPU ahead |
| f3-hard-05 | hard | 30 | D | 1 | 1 | Tie | 0.03246 | 0.116 | CPU ahead |
| f3-hard-06 | hard | 10 | B | 5 | 1000014 | CPU ahead | 0.03683 | 2.624 | CPU ahead |
| f3-hard-06 | hard | 10 | C | 5 | 5 | Tie | 0.03683 | 0.2359 | CPU ahead |
| f3-hard-06 | hard | 10 | D | 5 | 5 | Tie | 0.03683 | 0.04939 | CPU ahead |
| f3-hard-06 | hard | 30 | B | 5 | 1000014 | CPU ahead | 0.07636 | 2.576 | CPU ahead |
| f3-hard-06 | hard | 30 | C | 5 | 5 | Tie | 0.07636 | 0.1344 | CPU ahead |
| f3-hard-06 | hard | 30 | D | 5 | 5 | Tie | 0.07636 | 0.1329 | CPU ahead |
| f3-hard-07 | hard | 10 | B | 4 | 4000012 | CPU ahead | 0.2796 | 3.667 | CPU ahead |
| f3-hard-07 | hard | 30 | B | 4 | 2000011 | CPU ahead | 0.07615 | 3.65 | CPU ahead |
| f3-hard-07 | hard | 30 | D | 4 | 4 | Tie | 0.07615 | 0.1448 | CPU ahead |
| f3-hard-08 | hard | 10 | B | 2 | 3000011 | CPU ahead | 0.2058 | 3.089 | CPU ahead |
| f3-hard-08 | hard | 30 | B | 2 | 3000011 | CPU ahead | 0.1743 | 3.112 | CPU ahead |
| f3-medium-01 | medium | 10 | B | 2 | 4 | CPU ahead | 0.02646 | 1.783 | CPU ahead |
| f3-medium-01 | medium | 10 | C | 2 | 2 | Tie | 0.02646 | 0.03459 | CPU ahead |
| f3-medium-01 | medium | 10 | D | 2 | 2 | Tie | 0.02646 | 0.1222 | CPU ahead |
| f3-medium-01 | medium | 30 | B | 2 | 4 | CPU ahead | 0.3079 | 1.781 | CPU ahead |
| f3-medium-02 | medium | 10 | B | 1 | 2 | CPU ahead | 0.2039 | 1.038 | CPU ahead |
| f3-medium-02 | medium | 10 | C | 1 | 1 | Tie | 0.2039 | 0.2389 | CPU ahead |
| f3-medium-02 | medium | 10 | D | 1 | 1 | Tie | 0.2039 | 0.2058 | CPU ahead |
| f3-medium-02 | medium | 30 | B | 1 | 2 | CPU ahead | 0.156 | 1.05 | CPU ahead |
| f3-medium-03 | medium | 10 | B | 0 | 5 | CPU ahead | 0.1714 | 2.53 | CPU ahead |
| f3-medium-03 | medium | 10 | D | 0 | 0 | Tie | 0.1714 | 0.2717 | CPU ahead |
| f3-medium-03 | medium | 30 | B | 0 | 3 | CPU ahead | 0.02519 | 2.519 | CPU ahead |
| f3-medium-03 | medium | 30 | C | 0 | 0 | Tie | 0.02519 | 0.1368 | CPU ahead |
| f3-medium-03 | medium | 30 | D | 0 | 0 | Tie | 0.02519 | 0.1485 | CPU ahead |
| f3-medium-04 | medium | 10 | B | 0 | 3010 | CPU ahead | 0.107 | 2.047 | CPU ahead |
| f3-medium-04 | medium | 10 | D | 0 | 0 | Tie | 0.107 | 0.2083 | CPU ahead |
| f3-medium-04 | medium | 30 | B | 0 | 8 | CPU ahead | 0.04426 | 2.043 | CPU ahead |
| f3-medium-04 | medium | 30 | D | 0 | 0 | Tie | 0.04426 | 0.05089 | CPU ahead |
| f3-medium-05 | medium | 10 | B | 1 | 3010 | CPU ahead | 0.1074 | 3.625 | CPU ahead |
| f3-medium-05 | medium | 10 | D | 1 | 1 | Tie | 0.1074 | 0.1455 | CPU ahead |
| f3-medium-05 | medium | 30 | B | 1 | 2004 | CPU ahead | 0.0404 | 3.613 | CPU ahead |
| f3-medium-05 | medium | 30 | D | 1 | 1 | Tie | 0.0404 | 0.1351 | CPU ahead |
| f3-medium-06 | medium | 10 | B | 0 | 1007 | CPU ahead | 0.3375 | 0.6818 | CPU ahead |
| f3-medium-06 | medium | 30 | B | 0 | 10 | CPU ahead | 0.1197 | 0.7492 | CPU ahead |
| f3-medium-06 | medium | 30 | C | 0 | 0 | Tie | 0.1197 | 0.1421 | CPU ahead |
| f3-medium-06 | medium | 30 | D | 0 | 0 | Tie | 0.1197 | 0.2058 | CPU ahead |
| f3-medium-07 | medium | 10 | B | 2 | 1000011 | CPU ahead | 0.1698 | 1.36 | CPU ahead |
| f3-medium-07 | medium | 30 | B | 2 | 1000011 | CPU ahead | 0.03381 | 1.342 | CPU ahead |
| f3-medium-07 | medium | 30 | C | 2 | 2 | Tie | 0.03381 | 0.2694 | CPU ahead |
| f3-medium-07 | medium | 30 | D | 2 | 2 | Tie | 0.03381 | 0.0456 | CPU ahead |
| f3-medium-08 | medium | 10 | B | 0 | 6 | CPU ahead | 0.1838 | 4.561 | CPU ahead |
| f3-medium-08 | medium | 10 | C | 0 | 0 | Tie | 0.1838 | 0.2051 | CPU ahead |
| f3-medium-08 | medium | 10 | D | 0 | 0 | Tie | 0.1838 | 0.209 | CPU ahead |
| f3-medium-08 | medium | 30 | B | 0 | 6 | CPU ahead | 0.1056 | 4.612 | CPU ahead |
| f4-frontier-01 | frontier | 10 | B | 24 | 29 | CPU ahead | 0.1668 | 1.651 | CPU ahead |
| f4-frontier-01 | frontier | 30 | B | 23 | 29 | CPU ahead | 0.1074 | 1.672 | CPU ahead |
| f4-frontier-01 | frontier | 30 | C | 23 | 23 | Tie | 0.1074 | 0.2113 | CPU ahead |
| f4-frontier-01 | frontier | 30 | D | 23 | 23 | Tie | 0.1074 | 0.2094 | CPU ahead |
| f4-frontier-02 | frontier | 10 | B | 30 | 34 | CPU ahead | 0.05686 | 1.66 | CPU ahead |
| f4-frontier-02 | frontier | 10 | D | 30 | 30 | Tie | 0.05686 | 0.05925 | CPU ahead |
| f4-frontier-02 | frontier | 30 | B | 30 | 32 | CPU ahead | 0.09188 | 1.724 | CPU ahead |
| f4-frontier-02 | frontier | 30 | C | 30 | 30 | Tie | 0.09188 | 0.2439 | CPU ahead |
| f4-frontier-02 | frontier | 30 | D | 30 | 30 | Tie | 0.09188 | 0.2056 | CPU ahead |
| f4-frontier-03 | frontier | 10 | B | 27 | 36 | CPU ahead | 0.1068 | 1.617 | CPU ahead |
| f4-frontier-03 | frontier | 10 | D | 27 | 25 | Peer ahead | 0.1068 | 0.4323 | CPU ahead |
| f4-frontier-03 | frontier | 30 | B | 25 | 31 | CPU ahead | 0.1366 | 1.615 | CPU ahead |
| f4-frontier-03 | frontier | 30 | C | 25 | 25 | Tie | 0.1366 | 0.4307 | CPU ahead |
| f4-frontier-03 | frontier | 30 | D | 25 | 24 | Peer ahead | 0.1366 | 0.1733 | CPU ahead |
| f4-frontier-04 | frontier | 10 | B | 10021 | 13044 | CPU ahead | 0.239 | 1.826 | CPU ahead |
| f4-frontier-04 | frontier | 30 | B | 5020 | 9040 | CPU ahead | 0.07058 | 1.84 | CPU ahead |
| f4-frontier-04 | frontier | 30 | C | 5020 | 5020 | Tie | 0.07058 | 0.1709 | CPU ahead |
| f4-frontier-05 | frontier | 10 | B | 7031 | 15047 | CPU ahead | 0.04526 | 1.876 | CPU ahead |
| f4-frontier-05 | frontier | 10 | C | 7031 | 6029 | Peer ahead | 0.04526 | 0.1599 | CPU ahead |
| f4-frontier-05 | frontier | 10 | D | 7031 | 9024 | CPU ahead | 0.04526 | 0.1136 | CPU ahead |
| f4-frontier-05 | frontier | 30 | B | 4032 | 10041 | CPU ahead | 0.02123 | 1.863 | CPU ahead |
| f4-frontier-05 | frontier | 30 | C | 4032 | 4024 | Peer ahead | 0.02123 | 0.2459 | CPU ahead |
| f4-frontier-05 | frontier | 30 | D | 4032 | 5027 | CPU ahead | 0.02123 | 0.04452 | CPU ahead |
| f4-frontier-06 | frontier | 10 | B | 16017 | 17032 | CPU ahead | 0.2692 | 1.829 | CPU ahead |
| f4-frontier-06 | frontier | 30 | B | 13020 | 11031 | Peer ahead | 0.1081 | 1.82 | CPU ahead |
| f4-frontier-07 | frontier | 10 | B | 13000034 | 17000041 | CPU ahead | 0.1762 | 1.976 | CPU ahead |
| f4-frontier-07 | frontier | 30 | B | 10000022 | 15000045 | CPU ahead | 0.02545 | 1.973 | CPU ahead |
| f4-frontier-07 | frontier | 30 | C | 10000022 | 10000022 | Tie | 0.02545 | 0.2116 | CPU ahead |
| f4-frontier-07 | frontier | 30 | D | 10000022 | 11000027 | CPU ahead | 0.02545 | 0.153 | CPU ahead |
| f4-frontier-08 | frontier | 10 | B | 11000023 | 21000034 | CPU ahead | 0.2387 | 1.951 | CPU ahead |
| f4-frontier-08 | frontier | 30 | B | 10000024 | 17000033 | CPU ahead | 0.1066 | 1.954 | CPU ahead |
| f4-frontier-08 | frontier | 30 | C | 10000024 | 10000024 | Tie | 0.1066 | 0.3054 | CPU ahead |
| f4-frontier-08 | frontier | 30 | D | 10000024 | 10000026 | CPU ahead | 0.1066 | 0.1742 | CPU ahead |
| f4-hard-01 | hard | 10 | B | 34 | 43 | CPU ahead | 0.02664 | 1.919 | CPU ahead |
| f4-hard-01 | hard | 10 | C | 34 | 34 | Tie | 0.02664 | 0.1208 | CPU ahead |
| f4-hard-01 | hard | 10 | D | 34 | 34 | Tie | 0.02664 | 0.235 | CPU ahead |
| f4-hard-01 | hard | 30 | B | 34 | 43 | CPU ahead | 0.1812 | 1.932 | CPU ahead |
| f4-hard-02 | hard | 10 | B | 32 | 63 | CPU ahead | 0.1414 | 1.997 | CPU ahead |
| f4-hard-02 | hard | 10 | C | 32 | 32 | Tie | 0.1414 | 0.1417 | CPU ahead |
| f4-hard-02 | hard | 10 | D | 32 | 32 | Tie | 0.1414 | 0.1794 | CPU ahead |
| f4-hard-02 | hard | 30 | B | 32 | 61 | CPU ahead | 0.07666 | 1.971 | CPU ahead |
| f4-hard-02 | hard | 30 | C | 32 | 32 | Tie | 0.07666 | 0.1102 | CPU ahead |
| f4-hard-03 | hard | 10 | B | 37 | 57 | CPU ahead | 0.2007 | 6.173 | CPU ahead |
| f4-hard-03 | hard | 10 | C | 37 | 37 | Tie | 0.2007 | 0.2352 | CPU ahead |
| f4-hard-03 | hard | 30 | B | 37 | 57 | CPU ahead | 0.2356 | 6.17 | CPU ahead |
| f4-hard-04 | hard | 10 | B | 5026 | 10030 | CPU ahead | 0.08019 | 3.229 | CPU ahead |
| f4-hard-04 | hard | 10 | C | 5026 | 5026 | Tie | 0.08019 | 0.2654 | CPU ahead |
| f4-hard-04 | hard | 10 | D | 5026 | 5026 | Tie | 0.08019 | 0.2396 | CPU ahead |
| f4-hard-04 | hard | 30 | B | 5026 | 10030 | CPU ahead | 0.03118 | 3.189 | CPU ahead |
| f4-hard-04 | hard | 30 | C | 5026 | 5026 | Tie | 0.03118 | 0.05312 | CPU ahead |
| f4-hard-04 | hard | 30 | D | 5026 | 5026 | Tie | 0.03118 | 0.04437 | CPU ahead |
| f4-hard-05 | hard | 10 | B | 4014 | 7029 | CPU ahead | 0.03816 | 1.456 | CPU ahead |
| f4-hard-05 | hard | 10 | C | 4014 | 4014 | Tie | 0.03816 | 0.04797 | CPU ahead |
| f4-hard-05 | hard | 10 | D | 4014 | 4014 | Tie | 0.03816 | 0.06623 | CPU ahead |
| f4-hard-05 | hard | 30 | B | 4014 | 7026 | CPU ahead | 0.2048 | 1.463 | CPU ahead |
| f4-hard-06 | hard | 10 | B | 4000026 | 16000030 | CPU ahead | 0.02529 | 1.67 | CPU ahead |
| f4-hard-06 | hard | 10 | C | 4000026 | 4000026 | Tie | 0.02529 | 0.03438 | CPU ahead |
| f4-hard-06 | hard | 10 | D | 4000026 | 4000026 | Tie | 0.02529 | 0.1776 | CPU ahead |
| f4-hard-06 | hard | 30 | B | 4000026 | 14000019 | CPU ahead | 0.0303 | 1.653 | CPU ahead |
| f4-hard-06 | hard | 30 | C | 4000026 | 4000026 | Tie | 0.0303 | 0.5284 | CPU ahead |
| f4-hard-06 | hard | 30 | D | 4000026 | 4000026 | Tie | 0.0303 | 0.09431 | CPU ahead |
| f4-hard-07 | hard | 10 | B | 10000026 | 19000027 | CPU ahead | 0.137 | 1.653 | CPU ahead |
| f4-hard-07 | hard | 10 | C | 10000026 | 10000026 | Tie | 0.137 | 0.438 | CPU ahead |
| f4-hard-07 | hard | 10 | D | 10000026 | 10000026 | Tie | 0.137 | 0.1404 | CPU ahead |
| f4-hard-07 | hard | 30 | B | 10000026 | 16000030 | CPU ahead | 0.3296 | 1.677 | CPU ahead |
| f4-hard-08 | hard | 10 | B | 10000019 | 11000024 | CPU ahead | 0.2344 | 1.576 | CPU ahead |
| f4-hard-08 | hard | 30 | B | 10000019 | 11000024 | CPU ahead | 0.03257 | 1.53 | CPU ahead |
| f4-hard-08 | hard | 30 | C | 10000019 | 10000019 | Tie | 0.03257 | 0.1029 | CPU ahead |
| f4-hard-08 | hard | 30 | D | 10000019 | 10000019 | Tie | 0.03257 | 0.172 | CPU ahead |
| f4-medium-01 | medium | 10 | B | 14 | 16 | CPU ahead | 0.1389 | 0.9371 | CPU ahead |
| f4-medium-01 | medium | 10 | C | 14 | 14 | Tie | 0.1389 | 0.1778 | CPU ahead |
| f4-medium-01 | medium | 10 | D | 14 | 14 | Tie | 0.1389 | 0.1892 | CPU ahead |
| f4-medium-01 | medium | 30 | B | 14 | 16 | CPU ahead | 0.1065 | 0.9194 | CPU ahead |
| f4-medium-01 | medium | 30 | D | 14 | 14 | Tie | 0.1065 | 0.1795 | CPU ahead |
| f4-medium-02 | medium | 10 | B | 9 | 13 | CPU ahead | 0.03198 | 0.9737 | CPU ahead |
| f4-medium-02 | medium | 10 | C | 9 | 9 | Tie | 0.03198 | 0.1302 | CPU ahead |
| f4-medium-02 | medium | 10 | D | 9 | 9 | Tie | 0.03198 | 0.1561 | CPU ahead |
| f4-medium-02 | medium | 30 | B | 9 | 9 | Tie | 0.1359 | 0.9512 | CPU ahead |
| f4-medium-02 | medium | 30 | C | 9 | 9 | Tie | 0.1359 | 0.1389 | CPU ahead |
| f4-medium-02 | medium | 30 | D | 9 | 9 | Tie | 0.1359 | 0.1487 | CPU ahead |
| f4-medium-03 | medium | 10 | B | 6007 | 10011 | CPU ahead | 0.1166 | 1.055 | CPU ahead |
| f4-medium-03 | medium | 10 | C | 6007 | 6007 | Tie | 0.1166 | 0.1187 | CPU ahead |
| f4-medium-03 | medium | 10 | D | 6007 | 6007 | Tie | 0.1166 | 0.1363 | CPU ahead |
| f4-medium-03 | medium | 30 | B | 6007 | 8008 | CPU ahead | 0.1166 | 1.064 | CPU ahead |
| f4-medium-03 | medium | 30 | D | 6007 | 6007 | Tie | 0.1166 | 0.3001 | CPU ahead |
| f4-medium-04 | medium | 10 | B | 1015 | 3018 | CPU ahead | 0.04581 | 1.018 | CPU ahead |
| f4-medium-04 | medium | 30 | B | 1015 | 2018 | CPU ahead | 0.1445 | 1.059 | CPU ahead |
| f4-medium-04 | medium | 30 | C | 1015 | 1015 | Tie | 0.1445 | 0.2384 | CPU ahead |
| f4-medium-04 | medium | 30 | D | 1015 | 1015 | Tie | 0.1445 | 0.2034 | CPU ahead |
| f4-medium-05 | medium | 10 | B | 4013 | 10011 | CPU ahead | 0.2078 | 0.9522 | CPU ahead |
| f4-medium-05 | medium | 10 | D | 4013 | 4013 | Tie | 0.2078 | 0.2152 | CPU ahead |
| f4-medium-05 | medium | 30 | B | 4013 | 8016 | CPU ahead | 0.07741 | 0.9406 | CPU ahead |
| f4-medium-05 | medium | 30 | C | 4013 | 4013 | Tie | 0.07741 | 0.0905 | CPU ahead |
| f4-medium-05 | medium | 30 | D | 4013 | 4013 | Tie | 0.07741 | 0.2149 | CPU ahead |
| f4-medium-06 | medium | 10 | B | 4000014 | 8000019 | CPU ahead | 0.1503 | 1.15 | CPU ahead |
| f4-medium-06 | medium | 30 | B | 4000014 | 6000025 | CPU ahead | 0.05215 | 1.161 | CPU ahead |
| f4-medium-06 | medium | 30 | C | 4000014 | 4000014 | Tie | 0.05215 | 0.1213 | CPU ahead |
| f4-medium-06 | medium | 30 | D | 4000014 | 4000014 | Tie | 0.05215 | 0.1384 | CPU ahead |
| f4-medium-07 | medium | 10 | B | 4000009 | 10000020 | CPU ahead | 0.08191 | 1.143 | CPU ahead |
| f4-medium-07 | medium | 10 | C | 4000009 | 4000009 | Tie | 0.08191 | 0.1095 | CPU ahead |
| f4-medium-07 | medium | 10 | D | 4000009 | 4000009 | Tie | 0.08191 | 0.1974 | CPU ahead |
| f4-medium-07 | medium | 30 | B | 4000009 | 7000013 | CPU ahead | 0.1702 | 1.143 | CPU ahead |
| f4-medium-07 | medium | 30 | D | 4000009 | 4000009 | Tie | 0.1702 | 0.4996 | CPU ahead |
| f4-medium-08 | medium | 10 | B | 4000013 | 5000012 | CPU ahead | 0.1426 | 1.097 | CPU ahead |
| f4-medium-08 | medium | 30 | B | 4000013 | 5000012 | CPU ahead | 0.1118 | 1.13 | CPU ahead |
| f4-medium-08 | medium | 30 | D | 4000013 | 4000013 | Tie | 0.1118 | 0.4088 | CPU ahead |

The archive excludes the HMAC key and independently retained chain head.
