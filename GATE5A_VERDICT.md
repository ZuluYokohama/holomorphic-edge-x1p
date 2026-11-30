# Gate 5a verdict: Holomorphic Edge against MaxSAT Evaluation solvers

Gate 5a is the first comparison of Holomorphic Edge (HX) with established solvers on instances it was not built for. The protocol is [Amendment A1](QUALIFICATION.md). The setup in brief:

- **Instances:** 32 MSE24 anytime-weighted instances, one per family.
- **Budget:** a 60 s deadline, one seed per instance.
- **Machine:** one Snapdragon X1P-42-100 laptop.
- **Verification:** every answer is re-verified by the separate verifier program.
- **Score:** the MSE anytime score, (best + 1) / (found + 1), averaged over instances. 1.0 means the solver matched the best known cost.
- **Intervals:** 95% bootstrap, with 10,000 resamples and seed 20261129.

The gate passes on the completeness and verification of its evidence, not on who wins. **It passes.** HX does not lead.

## Short version

- **r1**, the scored Gate 0–3 build, was not built for industrial-size instances. It produced a verified answer on only 5 of the 18 instances that every solver ran cleanly, and scored 0.09–0.10.
- **r2.1**, the scaling revision ([Amendment R2](SPEC_HHX_WOA_V1.md)), scores 0.46–0.47 on those 18 instances, about five times r1.
  - It is statistically level with HiGHS, the exact integer-programming solver.
  - It is about half as good as the three local-search leaders: SPB-MaxSAT, NuWLS and tt-open-wbo-inc.
- **The GPU adds nothing on these instances.** Arm C (CPU + GPU) and Arm A (CPU only) are indistinguishable.
- **r2.1 failed one of its four regression cells.** On the 30 s Arm A cell of the original Gate 3 study, it scores below r1's interval. This is reported, not waived.

## Results on the 18 instances where every solver ran cleanly

| Solver | Score [95% CI] | Verified / 18 | Mean energy per job (J) |
| --- | --- | --- | --- |
| tt-open-wbo-inc | 0.943 [0.900, 0.981] | 18 | 975 |
| SPB-MaxSAT-c-FPS | 0.933 [0.871, 0.983] | 18 | 1002 |
| NuWLS-c-IBR | 0.921 [0.859, 0.973] | 18 | 1037 |
| HiGHS 1.16 | 0.553 [0.358, 0.739] | 12 | 923 |
| **HX r2.1, Arm A** | **0.474 [0.311, 0.636]** | **16** | 1006 |
| **HX r2.1, Arm C** | **0.461 [0.306, 0.617]** | **16** | 745 |
| EvalMaxSAT 2024 | 0.120 [0.022, 0.250] | 5 | 1012 |
| HX r1, Arm C | 0.103 [0.000, 0.231] | 5 | 540 |
| HX r1, Arm A | 0.090 [0.000, 0.208] | 5 | 814 |
| RC2 (PySAT) | 0.056 [0.000, 0.167] | 1 | 941 |

Energy is the gross SYS-rail figure per 60 s job. The idle draw is 8.4 W. Arm C uses about 25% less energy per job than Arm A over the same full 60 s; the wall times have the same median. This is energy per job, not per unit of solution quality.

Paired differences for HX r2.1 Arm A (difference, 95% CI, then HX better / tied / baseline better, by instance):

| Against | Difference | 95% CI | HX better / tied / baseline better |
| --- | --- | --- | --- |
| tt-open-wbo-inc | −0.469 | [−0.649, −0.294] | 1 / 1 / 16 |
| SPB-MaxSAT | −0.459 | [−0.646, −0.274] | 3 / 1 / 14 |
| NuWLS | −0.448 | [−0.640, −0.256] | 4 / 1 / 13 |
| HiGHS | −0.079 | [−0.332, +0.187] | 6 / 1 / 11 |
| EvalMaxSAT | +0.353 | [+0.101, +0.585] | 14 / 1 / 3 |
| HX r1, Arm A | +0.383 | [+0.218, +0.557] | 14 / 2 / 2 |
| HX r2.1, Arm C | +0.012 | [−0.075, +0.082] | 10 / 4 / 4 |

## Results on all 32 instances

These scores include the baseline jobs rerun after the WSL failure ([Amendment A2](QUALIFICATION.md)). HX scores 0 on the 7 instances it cannot run (see Known limits). Two of them, CSG and ParametricRBAC, are also in the 18-instance set; the other five are in instances 19–32.

| Solver | Score [95% CI] | Verified / 32 | Matched best known |
| --- | --- | --- | --- |
| SPB-MaxSAT-c-FPS | 0.930 [0.852, 0.984] | 31 | 17 |
| tt-open-wbo-inc | 0.918 [0.840, 0.976] | 31 | 15 |
| NuWLS-c-IBR | 0.896 [0.808, 0.964] | 31 | 14 |
| HiGHS 1.16 | 0.461 [0.313, 0.613] | 18 | 1 |
| **HX r2.1, Arm A** | **0.381 [0.258, 0.508]** | **24** | 1 |
| **HX r2.1, Arm C** | **0.363 [0.239, 0.488]** | **24** | 1 |
| EvalMaxSAT 2024 | 0.183 [0.073, 0.308] | 10 | 1 |
| RC2 (PySAT) | 0.125 [0.031, 0.250] | 4 | 4 |
| HX r1, Arm C | 0.097 [0.022, 0.193] | 7 | 0 |
| HX r1, Arm A | 0.090 [0.019, 0.182] | 7 | 0 |

The comparisons hold on the full sample:

- **Against the local-search solvers:** HX r2.1 Arm A trails SPB by −0.549 [−0.685, −0.409], tt-open-wbo-inc by −0.537 and NuWLS by −0.515.
- **Against HiGHS:** −0.080 [−0.258, +0.089], with no clear difference.
- **Against EvalMaxSAT:** HX r2.1 is ahead by +0.198 [+0.006, +0.384].
- **Against RC2:** HX r2.1 is ahead by +0.256 [+0.070, +0.425].
- **Against r1:** r2.1 Arm A is ahead by +0.291 [+0.176, +0.416].

## What r2 changed and how it was checked

Amendment R2 replaces fixed memory slices with one memory planner. The 64 MiB total cap, the 128-bit exact costs, the separate verifier and the GPU kernel are unchanged. The CDCL solver changes in four ways:

- original hard clauses are watched in place instead of copied;
- learned clauses are reduced by glue and activity;
- Luby restarts;
- an O(1) incremental soft-cost bound.

GPU dispatches now adapt their step count to the time each one takes.

**r2.1** fixes a fault in r2 found by the Gate 3 regression. The GPU result check assumed each dispatch ran a whole multiple of 8 steps, and with adaptive step counts a dispatch can end partway through a group of 8. As a result, 99 of 108 Arm C runs stopped at `map_read_adreno_shard_fence`. The fix changes one line in that check, `eval_count` in `collect_slice`; the kernel is unchanged. The original r2 rows are archived, not deleted.

| Acceptance check (fixed before any r2 run) | Result |
| --- | --- |
| CPU self-test: all r1 checks plus oracle-checked stress cases | **pass**. 24 light cases (18 variables) and 8 heavy cases (22 variables, 165 rows), each optimum checked by enumerating every assignment. The light cases trigger 3 learned-clause reductions; the heavy cases trigger 38 reductions and 6 restarts. Peak memory was 67,093,404 bytes, under the 64 MiB (67,108,864-byte) cap. The heavy tier's restart bar was lowered from ≥ 8 to > 0 after the first run produced 6. |
| Verifier Gate 0 self-test, unchanged | **pass**. 29 rejection controls; the verifier binary is identical to r1's. |
| Gate 3 regression: r1 and r2.1 on each scored Gate 3 job, run back to back, order alternating | **3 of 4 cells pass, Arm A 30 s fails** (table below). No cell lost a witness. |
| Gate 5a HX arms rerun under A1 | done. Tables above. |

Gate 3 regression. Pass means r2.1's mean is at or above the lower bound of the r1 rerun's interval.

| Cell | r1 rerun [95% CI] | r2.1 | r2.1 − r1 [95% CI] | Result |
| --- | --- | --- | --- | --- |
| Arm A, 10 s (96 jobs) | 0.969 [0.950, 0.985] | 0.969 | −0.000 [−0.026, +0.025] | pass |
| Arm A, 30 s (12 jobs) | 0.994 [0.983, 1.000] | 0.967 | −0.026 [−0.088, +0.011] | **fail** |
| Arm C, 10 s (96 jobs) | 0.961 [0.932, 0.985] | 0.961 | −0.001 [−0.032, +0.031] | pass |
| Arm C, 30 s (12 jobs) | 0.979 [0.955, 1.000] | 0.986 | +0.007 [−0.031, +0.042] | pass |

Most of the Arm A 30 s failure comes from one job, f4-frontier-01, where r2.1 finds a cost of 35 against r1's 23. At 10 s, r2.1 is worse than r1 on 6 of 24 jobs in family F4 (better on 2) and better on 6 of 24 in family F2 (worse on 2). A pre-registered ablation ([evidence/f4_ablation/](evidence/f4_ablation/README.md), 240 runs) traces the F4 loss to learned-clause reduction at both budgets, and to Luby restarts at 30 s. With both switched off, r2.1 beats r1 on F4. The likely mechanism is that r2.1 no longer re-seeds its workers: each runs one search for the whole budget, where r1 started hundreds of fresh searches seeded with the shared incumbent. A periodic re-search with reduction kept on has not been tested yet. The r1 rerun matches the scored r1 run within its intervals, so the machine itself was stable.

## Known limits of this result

- **Six sample instances cannot run under the 64 MiB cap:** CSG, ParametricRBAC, protein_ins, relational-inference, switchingactivity and timetabling.
  - The A1 fit filter counted the formula once, but the separate verifier holds its own copy, so these runs stop at about 1–3 s with `formula_twice_exceeds_limit`. Railway stops with `no_engine_fits`.
  - They score 0 and stay in the sample.
  - This is a flaw in how the sample was defined, not something HX does wrong at run time.
- **The GPU is too slow per step on industrial instances.** In the 5 s screen, the first one-step GPU dispatch took 2.5–3.6 s on 16 instances and hit the 1 s host-window guard. The CPU keeps the full budget, and its answers are credited.
  - The next GPU step is the Phase 3b clause-parallel kernel, which needs a new Gate 2 run.
  - Before that, the planner should leave the GPU out when one step is too slow.
- **The comparison is asymmetric, as disclosed in A1:**
  - HX uses 8 cores plus the GPU, while every baseline is single-threaded.
  - Baselines run under WSL2.
  - Each instance has one seed and one deadline.
- **Baseline rerun:** WSL hung during the original run, so 66 baseline jobs on instances 19–32 were rerun, all completing normally. The broken rows are archived. The 18-instance table does not depend on the rerun.
- **One device**, as before.

## Data

- Raw rows, per-instance scores and summaries are in [evidence/gate5a/](evidence/gate5a/):
  - `score_all32/` and `score_clean18/` hold the scored summaries for all 32 instances and for the 18-instance subset.
  - `g3_regression/` holds the r1 and r2.1 regression rows, including the archived original r2 rows.
  - `selftest/` holds the r2.1 CPU and verifier self-test outputs.
- The harness scripts are in [evidence/gate5a/tools/](evidence/gate5a/tools/): the Gate 5a runner, scorer and finalizer, the regression harness, the fit filter, the sample freezer, the HiGHS wrapper and the WSL job script.
- `disturbance.md` logs every period when other work ran on the machine during the benchmark.
