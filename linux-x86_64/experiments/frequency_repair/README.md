# Exact-cost repair of a hard-feasible radio plan

The C solver uses Shift's complete hard-constraint search to obtain a seed with the original frequency domains and distance rules. From that seed, a one-variable neighborhood can improve interference while preserving every hard constraint. Every admissible move uses exact cost differences. The approach applies established one-opt and tabu search to the project's weighted COST request format.

For a radio and candidate frequency, the solver keeps the sum of co-channel and adjacent-channel penalties incident to that radio and the count of violated hard rules. Moving one radio changes the opposite endpoints' unary entries at its old and new frequency and immediate neighbors. Hard counters change on adjacent rules only. Self penalties form an assignment-independent constant. Directionally normalized duplicate penalties and duplicate hard rules retain their multiplicity. Costs use unsigned 128-bit arithmetic. The ABI admits fewer than 2³¹ pair rows, each with a maximum individual coefficient of 2⁶³−1.

The deterministic walk takes a downhill move when it finds one in its sampled neighborhood. When that fails it scans further for an improving or sideways/uphill admissible move. A short reverse-move prohibition, an aspiration exception for a new best and occasional perturbations limit immediate cycling. A local optimum or coupled equality component can keep a valid target plan outside this neighborhood. Unresolved search returns `UNKNOWN`. Infeasibility credit requires a hard-search contradiction or a proved over-budget self-term constant.

## Interface and diagnostics

`engine.prepare()` compiles the C11 shared object with the detected compiler before request admission. `engine.solve(case, deadline_ns, publish)` accepts only `domains`, `rules`, `costs` and the integer `budget`. It publishes a plan after a fresh scan of original domains, hard predicates and the entire soft objective. The 64 MiB cap includes packed FFI buffers, C output and the one shared search/repair arena. The Python request object, process RSS and optional post-run diagnostic copies have separate accounting.

`last_metrics()` records a feasible seed, cost limbs, moves, uphill moves, strict incumbent improvements, candidate checks, and arena use. Combine score limbs as `(hi << 64) + lo`. `last_plan()` makes an opt-in copy of the saved best hard-feasible assignment, potentially above budget and returned after an `UNKNOWN` result. A new request clears the previous calling thread's diagnostic buffer. A caller should keep these vectors private. The service's `publish` callback always retains its exact original threshold.

## Reproduce correctness checks

```bash
python3 -B -m unittest experiments.frequency_repair.test_engine
python3 -B -m experiments.frequency_repair.artifacts.review_cases
cc -O1 -std=c11 -g -Wall -Wextra -Werror -fno-omit-frame-pointer -no-pie -fsanitize=address,undefined -fno-sanitize-recover=all experiments/frequency_repair/artifacts/review_state.c -o /tmp/repair-state-review
/tmp/repair-state-review
```

The test suite exhaustively checks individual assignment transitions, compares published plans and infeasibility claims with brute force on 150 seeded cases, exercises signed-label endpoint cases and verifies an uphill escape on six radios. A separately written review covered 76 public-interface cases and 1,500 legal moves, including 541 states with a cost above 2⁶⁴−1. All 73,500 independently rescored unary entries and hard counters agreed. [Correctness receipt](artifacts/correctness.json)

## Siemens development diagnostic

The code and input adapter were frozen before running the four previously opened Siemens cases. Each in-process native request has ten seconds and the same filtered quality budget used in the earlier weighted diagnostics. The probe records source and binary hashes, checks the ordered request digests against v2, independently scores each privately retained assignment under the original directed source rows, and reports threshold-qualified publications separately. The full-service paired comparison, buyer workflow and held-out networks are outside this development diagnostic.

The repair solver met **0 of 4** archived quality targets in ten seconds. The four independently checked hard-feasible incumbents improved their seeds while retaining excess filtered interference. These diagnostics do not qualify a published answer at the frozen quality level.

| Siemens case | Seed score | Checked best | Target | Excess over target | Moves |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 | 29,017,989,930 | 454,115,933 | 220,011,826 | 106.41% | 43,184 |
| 2 | 18,481,500,794 | 1,932,032,285 | 1,427,367,441 | 35.36% | 21,566 |
| 3 | 18,140,113,000 | 1,174,097,046 | 518,581,317 | 126.41% | 23,453 |
| 4 | 64,992,859,372 | 13,333,820,349 | 7,724,646,787 | 72.61% | 13,378 |

Scores are integer units at a scale of 10⁸ per interference-score unit. C arena plus packed FFI buffers peaked at 22,970,872 bytes. Each vector stayed in the owner-private local evidence directory. [Row-level diagnostic and private receipt digests](development-probe-v1.json)

For replay, extract the source archive into an empty directory, change into that directory and invoke the command below with absolute paths. Use the existing pinned COST data cache and a new private receipt directory outside the extraction directory. The source archive contains code, metadata and the earlier aggregate development report. It contains no source plans or network inputs.

```bash
python3 -B -m experiments.frequency_repair.development_probe --archive /absolute/path/repair-v1-source.tar.gz --output /absolute/path/new-report.json --private /absolute/path/new-private-directory
```

[Frozen source archive](artifacts/repair-v1-source.tar.gz) · [Siemens diagnostic receipts](development-probe-v1.json)
