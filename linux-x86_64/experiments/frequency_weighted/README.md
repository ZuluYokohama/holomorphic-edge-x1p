# Exact interference-budget engine

This Linux C11 engine extends `frequency_shift` with nonnegative integer co-channel and adjacent-channel penalties. A complete answer must satisfy every hard rule and an inclusive interference budget. Inputs contain exactly `domains`, `rules`, `costs` and `budget`; names, scales and historical assignments remain with the independent recorder.

```python
from experiments.frequency_weighted import engine
engine.prepare()  # compile/load before admitting requests
status = engine.solve(case, absolute_monotonic_ns_deadline, publish)
metrics = engine.last_metrics()
```

A cost row `[u,v,w0,w1]` charges `w0` at equal physical integer frequencies and `w1` at separation one. Duplicate rows add. Self rows charge their co-channel value. Each weight and the budget must fit `0..2^63-1`. Hard propagation uses the exact multiword bitset Shift kernel.

`FEASIBLE` delivers a complete budget-compliant allocation. `INFEASIBLE` requires exhausted complete search. An expired deadline returns `UNKNOWN`; exhausted native workspace returns `RESOURCE_LIMIT`. These unresolved statuses never prove infeasibility. The shared 64 MiB cap covers C search memory and the packed FFI input/output buffers, not the Python host, source verifier or external control runtimes.

Version 2 adds to already committed costs the minimum charge each unresolved variable must pay to its fixed neighbors. Its minimum ranges over the variable's current hard domain. These edge groups are disjoint. Costs between two unresolved endpoints are nonnegative, so the sum gives a lower bound on every completion. Search can also reject a specific frequency using its charge plus the other groups’ minima. A reversible table updates at most three physical frequencies per affected edge as endpoints become fixed. Exact multiword totals support subtraction during backtracking. Budget comparisons saturate at `budget+1`. The estimated charges between unresolved neighbors only order candidates. Search reuses the ordering within a frame.

The [positive-interference campaign](../frequency_weighted_study/README.md) separates Siemens development from reserved Swisscom/K confirmation.

```sh
python3 -B -m unittest experiments.frequency_weighted.test_engine -q
```

Differential testing compares 2,201 budget decisions over 630 tiny CSPs with exhaustive enumeration of 50,337 assignments. The 180 high-weight cases stress backtracking with duplicate rows and weights up to `INT64_MAX`. Targeted tests cover multiple carries, exact threshold equality, signed and multiword positions, original directed Decimal costs, hard predicates, deadline expiry, invalid schemas and the native workspace cap. All seven tests passed with optimized C and with AddressSanitizer and UndefinedBehaviorSanitizer. [Correctness record](artifacts/v2-correctness.json)

In a four-radio regression, each of two free radios must match one fixed radio at a cost of four. At budget seven, the archived version 1 takes two branch decisions to establish infeasibility. Version 2 proves it before branching. At budget eight, both return the same assignment after two decisions.

Both versions returned `UNKNOWN` on all four Siemens development cases at ten seconds each. The stronger bound produced zero qualifying results in this diagnostic. All four version 2 request digests matched both archived version 1 caller passes. [Baseline probe](development-probe-v1.json) · [Version 2 probe](development-probe-v2.json)

To replay, extract the version 2 source archive to an empty directory and put the archive itself under `experiments/frequency_weighted/artifacts/` in that directory. With the pinned COST259 source files in the local cache, run

```sh
python3 -B -m experiments.frequency_weighted.development_probe --output /tmp/weighted-v2-replay.json
```

[Baseline kernel and probe source](artifacts/v1-weighted-kernel.tar.gz) · [Version 2 probe source](artifacts/v2-weighted-probe-source.tar.gz)
