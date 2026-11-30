# Exact positive-interference evaluation

This cycle extends the zero-interference planner to an explicit interference budget. The candidate and both external controls receive the same frequency domains, hard distance rules, co/adjacent integer penalties and inclusive budget. Historical assignment bodies and scenario names are withheld from each solver.

The primary quality target is the best complete source assignment independently verified under the scenario's own significance policy. Ratings strictly below `MINIMAL_SIGNIFICANT_INTERFERENCE` are discarded before planning, as specified in the [original format](https://fap.zib.de/problems/COST259/documentation/file_formats-1_0/node5.html). The verifier also reports the raw, unfiltered sum. Both objectives coincide on the reserved Swisscom and K cases. Matching an archived plan does not prove optimality. The Siemens development objective differs from the earlier raw-zero Bradford objective; the reports identify that difference.

The split and ten-second clock are fixed in [protocol.json](protocol.json). All four Siemens files are development; K and Swisscom are reserved confirmation networks. Source metadata does not establish K's geographic separation from Bradford. COST source data is authorized for method development and evaluation; source and allocation bodies stay in private caches and are excluded from publication.

Controls use pinned OR-Tools CP-SAT and Choco 6.0.2, each with one worker. CP-SAT models both implications of each cost indicator. Its conservative overflow guard returns `RESOURCE_LIMIT` when the sum of all co/adj coefficients exceeds `2^62-1`; all six source models are below this limit. Choco uses its ordinary scalar constraint for small sums and exact base-1024 carries for larger budgets. The identity `sum(weight × indicator) + nonnegative slack = budget` avoids rounding into Choco's 32-bit integer scalar. Each carry column fits int32 with the checked 500,000-positive-term limit. Domain labels used by this source cohort fit the Java integer constraint range.

The persistent Choco transport, pinned runtime installation, parent-death signal and watchdog cleanup are reused from `frequency_choco`. Its Java model is separately compiled and hashed. Model construction and binary packing are inside the request clock. The Python adapter owns one JVM per benchmark worker.

Run the control checks with the pinned environment:

```sh
/home/jt0/.cache/holomorphic-edge/frequency-venv/bin/python -B -m unittest experiments.frequency_weighted_study.test_controls -q
```

The exhaustive control check covers 210 random tiny weighted CSPs per method, signed domains, all three hard predicates, self and duplicate cost rows, positive and zero budgets, int32/int63 boundary carries, empty domains, deadline expiry and transport reuse. It validates correctness; no source network is solved by this test.

Benchmark instructions and outcomes will accompany the measured source freeze. Passing this historical test would justify a broader pilot, not demonstrate buyer or consumer value.
