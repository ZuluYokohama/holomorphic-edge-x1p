# F4 ablation

This ablation asks why HX r2.1 Arm A scores below r1 on the Gate 3 F4 coupled-separator family. That gap is the failed Arm A 30 s cell in [GATE5A_VERDICT.md](../../GATE5A_VERDICT.md).

The design, scoring and attribution rule were committed before any result was scored, in commit `003acf6`, in the docstring of [tools/f4_ablate.py](tools/f4_ablate.py). The variants come from two compile-time switches in `src/hx1p_oryon_cdcl_wmaxsat.c`, both defaulting to 0. The `base` build is byte-identical to the r2.1 runner ([binaries.json](binaries.json)).

The run covered 48 jobs (24 F4 cases at 10 s and at 30 s, Arm A) across 5 versions, 240 runs in total, on 2026-11-30. Every run exited normally.

## Result

Mean score with 95% bootstrap CI. The reference for each job is the best cost over all five versions and the scored r1 run.

| Version | 10 s | 30 s |
| --- | --- | --- |
| r1 | 0.942 [0.890, 0.985] | 0.928 [0.872, 0.975] |
| r2.1 | 0.910 [0.846, 0.965] | 0.893 [0.811, 0.962] |
| r2.1, restarts off | 0.931 [0.880, 0.973] | 0.936 [0.868, 0.992] |
| r2.1, reduction off | 0.979 [0.952, 0.998] | 0.982 [0.961, 1.000] |
| r2.1, both off | **0.987 [0.961, 1.000]** | **0.996 [0.988, 1.000]** |

Paired differences against r2.1 (95% CI, then cases better / tied / worse):

| Variant | 10 s | 30 s |
| --- | --- | --- |
| restarts off | +0.021 [−0.015, +0.061], 6 / 16 / 2 | **+0.044 [+0.012, +0.087]**, 7 / 17 / 0 |
| reduction off | **+0.069 [+0.008, +0.132]**, 7 / 15 / 2 | **+0.090 [+0.026, +0.168]**, 7 / 16 / 1 |
| both off | **+0.077 [+0.012, +0.146]**, 7 / 15 / 2 | **+0.103 [+0.032, +0.187]**, 8 / 16 / 0 |

With both switches off, the variant beats r1 at both budgets. At 10 s the difference is +0.044 [+0.008, +0.090]; at 30 s it is +0.068 [+0.024, +0.122]. It is never worse than r1 on any case.

## Verdict under the pre-registered rule

- **Learned-clause reduction is implicated** at both budgets.
- **Luby restarts are implicated** at 30 s.
- **Nothing is left over to attribute.** With both switches off, the variant is not below r1, so no regression remains to assign to the changes this run could not switch off (in-place watches, the incremental bound, VSIDS re-sift, the memory planner). On F4, those changes are net positive.

## Mechanism: a hypothesis, not tested here

The runner's CPU statistics show what switching off reduction actually changes:

| Version | Median searches per run | Median conflicts per run |
| --- | --- | --- |
| r2.1 (also with restarts off) | 4 | 5.9–6.9 M |
| r1 | 366–392 | 3.9–4.1 M |
| reduction off / both off | 950–1360 | 5.8–7.2 M |

- **r2.1 never leaves its first search.** Each of the 4 workers runs one search for the whole budget.
- **With reduction off, the full learned table ends the search.** The worker then starts a fresh search with a new seed and the shared verified incumbent. This is r1's behavior, but at r2's higher speed.

So the gain on F4 probably comes from **frequent worker-level re-seeding that brings in the incumbent**, not from holding more learned clauses.

Switching reduction off is not the fix. On the large MSE24 instances, a search that stops when the table fills is what kept r1 at 0.09. The next experiment is to keep reduction on and add a periodic worker-level re-search, for example every N conflicts or every Luby block, that injects the incumbent. It should then be checked on F4, on the full Gate 3 regression and on the Gate 5a sample.

## Limits

- One run per version per job. The multi-threaded search is not deterministic, so single-case differences are anecdotes.
- F4 only. F2, where r2.1 improved on r1, was not ablated, so switching these features off may cost there.
- Arm A only.

## Files

- [summary.json](summary.json): all means, intervals and paired differences, with the costs for each case.
- [results.jsonl](results.jsonl): one row per run, including the CPU statistics.
- [f4ab_run.log](f4ab_run.log): the console log of the run.
