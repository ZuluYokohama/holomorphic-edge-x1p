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

Both original Siemens development passes failed: every solver missed all four quality targets, and Choco had three worker errors. The [full development report](siemens-development-v1.md) contains the frozen source archive, all 24 outcomes and replay instructions. Passing a future historical confirmation would justify a broader pilot; buyer or consumer value needs actual operating evidence.

## Choco heap on the Siemens development cases

The original 384 MiB weighted Choco run recorded three worker errors across two passes. A separate reproduction on Siemens 3 captured a Java heap exhaustion during scalar constraint construction. The cause of the original Siemens 2 error remains unconfirmed. [Original results](siemens-development-v1.md) · [384 MiB diagnostic](diagnostics/siemens3-choco-384m.json)

The weighted control now starts with a 2 GiB maximum JVM heap. A single ten-second development pass verified the live heap setting and the synthetic warmup. All four Siemens requests reached the deadline without a verified plan. Each JVM produced zero stderr bytes and the caller recorded zero worker errors.

| Request | Recorded status | Peak sampled JVM RSS, KiB | JVM main thread sampled around four seconds |
| --- | --- | ---: | --- |
| Siemens 1 | UNKNOWN | 373,512 | Constraint solver |
| Siemens 2 | INTERRUPTED | 1,256,908 | Weighted scalar construction |
| Siemens 3 | UNKNOWN | 823,388 | Constraint solver |
| Siemens 4 | INTERRUPTED | 1,742,224 | Request or model construction |

On Siemens 2 and 4, deadline cleanup killed the live JVM and started a fresh worker. Each stack sample locates a single instant. This health pass compares neither speed nor quality across solvers. The source archive reconstructs the four requests from the owner's private COST259 cache. [2 GiB health receipt](diagnostics/siemens-choco-2g.json) · [Frozen diagnostic sources](diagnostics/siemens-choco-2g-sources.tar.gz)
