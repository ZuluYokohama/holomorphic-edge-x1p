# SAT engine and encoding comparison on 15 exposed FCC states

Glucose4 had the lowest median time to a source-verified Texas plan among four installed native engines given identical clauses. Changing both cardinality encodings reduced its native search time on Texas. Across two warm-process passes over all 15 opened states, the change increased p95 in one pass and decreased it in the other. It returned one fewer retune in Georgia in both passes.

## Native engines on the original Texas clauses

The 101-station Texas request determined positive p95 in the preceding [FCC presolve study](presolve-sat-open15.md). All engines received the same ordered 25,928 clauses, 3,686 variables and prior-channel phase preferences. Every engine returned a verified plan with 41 retunes in each of three shuffled passes on an Intel Core i7-7700HQ.

| Engine | Median caller time (ms) | Median native search (ms) | Decisions | Conflicts | Propagations |
| --- | ---: | ---: | ---: | ---: | ---: |
| Glucose4 | 91.27 | 34.68 | 2,474 | 1,216 | 397,660 |
| CaDiCaL 1.9.5 | 115.99 | 51.23 | 2,123 | 1,486 | 569,508 |
| CaDiCaL 1.5.3 | 133.53 | 65.23 | 2,888 | 2,011 | 760,675 |
| MiniSat 2.2 | 140.63 | 89.23 | 5,822 | 3,132 | 1,621,700 |

A timing trial began before request serialization and ended after the caller checked the complete plan against the normalized constraints and the original FCC data. The caller enforced the same two-second deadline on every spawned worker. CaDiCaL's pinned Python bindings do not implement asynchronous interruption. The caller can terminate a worker when it misses that deadline. Every trial here completed on time.

## Equivalent encodings in Glucose4

The second screen changed how the model expresses at most one channel per station and the global cap on retunes. Each combination ran three times in a shuffled order, using the same original Texas cap. The caller verified 41 retunes in each trial.

| Station at-most-one | Retune cap | Variables | Clauses | Median caller time (ms) | Median search (ms) | Propagations |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Sequential | Sequential | 3,686 | 25,928 | 86.25 | 35.41 | 397,660 |
| Pairwise | Sequential | 2,134 | 36,395 | 177.76 | 121.18 | 918,605 |
| Sequential | Totalizer | 3,622 | 27,611 | 143.75 | 90.62 | 952,839 |
| Pairwise | Totalizer | 2,070 | 38,078 | 79.89 | 22.55 | 211,537 |

Each change alone increased median caller time on Texas. In combination they increased input clauses by 47% and reduced native search propagations by 47%. Selecting on the Texas screen exposes the full-cohort experiment to selection bias because Texas appears again and sets the nearest-rank p95 of 15 positives.

## All 15 opened states

| Glucose4 configuration | Timely positive plans, each pass | Caller p95, pass 1 / 2 (ms) | Caller median, pass 1 / 2 (ms) | Total retunes, each pass |
| --- | ---: | ---: | ---: | ---: |
| Sequential / sequential | 15/15 | 94.32 / 92.63 | 1.70 / 2.27 | 119 |
| Pairwise / totalizer | 15/15 | 103.95 / 83.48 | 1.82 / 2.39 | 118 |

Both configurations reported all 15 impossible controls infeasible in each pass with zero invalid plans or false infeasibility reports. The alternative reduced Georgia's first feasible plan from 11 retunes to 10. All other costs matched. It returned faster in 3/15 and 4/15 states. Texas native search took 22.45 / 22.82 ms with the alternative and 36.78 / 35.76 ms with the baseline. Encoding took 21.48 / 13.02 ms and 11.58 / 12.08 ms, respectively. The caller results include encoding, IPC and independent verification as well as native search.

These measurements support retaining the existing Glucose4 control in a future evaluation. The two full passes provide no repeatable caller p95 gain from changing the encoding on this exposed population. The first-feasible retune counts carry no minimum-cost certificate.

## Reproduce

The [experiment code](encoding_matrix.py) fixes the four engine choices, admissible encodings, selection and shuffled orders. The native-engine screen retains the fastest three-run median with three verified plans at least as good as the original control on Texas. Three alternative encodings are then tried on that engine, for at most seven distinct setups. The full-cohort stage includes the original control, the selected engine with original clauses, and the fastest eligible encoding, removing duplicates. Every worker first solves the same synthetic warm-up before its timed schedule.

The [receipt](profiles/encoding-matrix-open15.json) includes 24 Texas-screen trials and 120 full-cohort trials, complete plans, native counters, per-request ordered CNF hashes, source hashes, dependency versions and raw caller clocks. The sequential model's complete ordered clauses matched the published control on all normalized cases. A separate differential test checked every complete assignment under each of four encodings across 223 generated problem/cap combinations, a total of 7,864 projected assignments. The test rotated the four native engines over the 64 generated inputs.

From the repository root, use the Python 3.12 environment from [the locked dependencies](../frequency_repack/requirements.lock) and the [historical source cache](../frequency_repack_historical/README.md).

```bash
python -B -m experiments.frequency_search.encoding_matrix test
python -B -m experiments.frequency_search.encoding_matrix replay --out experiments/frequency_search/profiles/encoding-matrix-open15.json
python -B -m experiments.frequency_search.encoding_matrix run --out /tmp/fcc-encoding-matrix-new.json
```

The receipt SHA-256 is `862cd847333595721b9df9a9cda8aadf22a0e921195efdd76ce3efd43bfec788`. The replay rechecks every plan and its recorded retune count against the source data, regenerates the encoded clause identities, and checks the schedule and source pins. All 15 states were available to investigators before this engineering comparison.
