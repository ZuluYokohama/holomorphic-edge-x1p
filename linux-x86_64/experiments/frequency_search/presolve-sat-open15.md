# Presolve before SAT/PB on 15 opened FCC states

On the 15 historical FCC states already opened at commit `135f1cd8bb9080c30d596c7f6e6909bb963bc01b`, singleton and retune-cap propagation increased positive-request p95 by 85.0% and 83.7% across two warm-process runs. Both SAT variants returned independently verified plans for every positive, with the same retune count on each state and 119 retunes across the 15 plans. These are engineering observations on exposed inputs. The sample has 15 positives, so its nearest-rank p95 is the largest observation, Texas.

| Method | Verified positives, each pass | p95, pass 1 / 2 (ms) | Median, pass 1 / 2 (ms) |
| --- | ---: | ---: | ---: |
| SAT/PB | 15/15 | 95.64 / 105.55 | 2.16 / 2.28 |
| Presolve + SAT/PB | 15/15 | 176.89 / 193.91 | 1.89 / 2.33 |
| Propagation search | 15/15 | 356.93 / 404.68 | 1.24 / 1.89 |
| Greedy | 14/15 | 2,000 / 2,000 | 1.49 / 2.08 |

Each run also included all 15 impossible-cap controls. The three complete solvers reported all 15 infeasible. Greedy produced no proposal on these controls. All arms had zero invalid returned plans or false infeasibility reports on positives. Presolve + SAT/PB was faster than plain SAT/PB on 11/15 states in the first pass and 10/15 in the second. The [caller receipt](profiles/presolve-sat-open15.json) contains all 240 rows, matched retune counts, startup times and decisions. The [engineering protocol](protocol-reduced-sat-open15.json) fixes the exposed population, ordering and clock. The two runs took place on an Intel Core i7-7700HQ with Linux x86-64 and CPython 3.12.

## Where Texas spent its time

Presolve alone took 18.21 ms on Texas in the separate single-pass measurement. It fixed five of 101 stations, reduced the number of station/channel choices from 1,654 to 1,564, and removed 3,320 of 20,254 forbidden pairs. Two fixed stations changed channels, leaving a residual cap of 39 and an original cap of 41. Across all 15 positives, 163 of 295 stations, 2,190 of 4,316 domain values and 18,598 of 34,453 pairs remained. Median presolve time was 0.110 ms on positives and 0.009 ms on impossible-cap controls.

In a separate two-pass phase profile, both methods sent the original Texas problem through the same caller boundary. The elapsed time from request delivery to the decoded first candidate grew substantially. Checking that candidate against the published interference data took less than 2 ms in each run.

| Caller phase in Texas | SAT/PB, pass 1 / 2 (ms) | Presolve + SAT/PB, pass 1 / 2 (ms) |
| --- | ---: | ---: |
| Start to completed request send and payload digest | 21.81 / 22.46 | 21.79 / 20.46 |
| Completed send to decoded candidate at checker entry | 73.19 / 62.49 | 184.44 / 168.34 |
| Normalized request verification | 1.24 / 1.16 | 1.40 / 1.19 |
| Original source verification | 1.71 / 1.39 | 1.40 / 1.54 |
| Full caller return | 97.96 / 87.50 | 209.03 / 191.55 |

Isolated, warmed calls to the same SAT/PB implementation counted the input clauses, native variables and Glucose work in Texas. Each method produced identical counters in both orders. The smaller encoding took more decisions, conflicts and unit propagations to reach the first feasible assignment. Native search time increased by 88–92 ms. Presolve itself took another 15.78–16.42 ms in these calls. The measurements do not isolate which changes to the encoding or variable order caused the extra search.

| Native measure, Texas | SAT/PB | Presolve + SAT/PB |
| --- | ---: | ---: |
| Input clauses | 25,928 | 22,073 |
| Native variables | 3,686 | 3,374 |
| Decisions | 2,474 | 7,102 |
| Conflicts | 1,216 | 4,329 |
| Unit propagations | 397,660 | 1,312,627 |
| Restarts | 6 | 12 |
| Native search, pass 1 / 2 (ms) | 33.77 / 34.99 | 125.87 / 122.95 |

The [phase receipt](profiles/presolve-sat-open15-phases.json) stores the 60 caller trials and four native Texas trials. Native timings exclude IPC and source verification. The caller waited for cold process imports and ran an identical, independently checked two-station warm-up before completing the timed schedule. Both SAT variants called Glucose during that warm-up.

## Reproduce

Run from the repository root with the Python 3.12 environment from [the dependency lock](../frequency_repack/requirements.lock) and the [historical source cache](../frequency_repack_historical/README.md). The focused test compares the full solution sets before and after presolve on 220 tiny deterministic inputs and every admissible cap, totaling 949 input/cap combinations. It also checks the actual SAT implementation, unary self-conflicts, tautological pairs, residual cap accounting and an expired deadline.

```bash
python -B -m unittest experiments.frequency_search.test_reduced_sat -v
python -B -m experiments.frequency_search.compare_reduced_sat replay --out experiments/frequency_search/profiles/presolve-sat-open15.json
python -B -m experiments.frequency_search.profile_reduced_phases replay --out experiments/frequency_search/profiles/presolve-sat-open15-phases.json
python -B -m experiments.frequency_search.compare_reduced_sat run --out /tmp/fcc-open15-new.json
python -B -m experiments.frequency_search.profile_reduced_phases run --out /tmp/fcc-open15-phases-new.json
```

The original caller receipt SHA-256 is `07157fe5609a1276318f56ea24a44bada6d368a6079a1a5acb83a930326fc03d`. The phase receipt SHA-256 is `4d1778d5627d168bc3964751f88313c42d2ebcfc1bc1bfe4809585954c7a9be9`. Each replay rechecks every returned plan against both verifiers and the original retune cap using pinned source bytes. Fresh timing runs write new files.
