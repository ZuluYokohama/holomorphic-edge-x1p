# Exact interference-budget engine

This Linux C11 engine extends `frequency_shift` with nonnegative integer co-channel and adjacent-channel penalties. A complete answer must satisfy every hard rule and an inclusive interference budget. Inputs contain exactly `domains`, `rules`, `costs` and `budget`; names, scales and historical assignments remain with the independent recorder.

```python
from experiments.frequency_weighted import engine
engine.prepare()  # compile/load before admitting requests
status = engine.solve(case, absolute_monotonic_ns_deadline, publish)
metrics = engine.last_metrics()
```

A cost row `[u,v,w0,w1]` charges `w0` at equal physical integer frequencies and `w1` at separation one. Duplicate rows add. Self rows charge their co-channel value. Each weight and the budget must fit `0..2^63-1`. C arithmetic saturates at `budget+1`, an exactly representable uint64 sentinel, so a sum exceeding the budget cannot wrap into apparent feasibility. Search maintains fixed-endpoint charges reversibly; cost estimates against unresolved neighbors order values without pruning. Hard propagation uses the original exact multiword bitset Shift kernel.

`FEASIBLE` delivers a complete budget-compliant allocation. `INFEASIBLE` requires exhausted complete search. An expired deadline returns `UNKNOWN`; exhausted native workspace returns `RESOURCE_LIMIT`. These unresolved statuses never prove infeasibility. The shared 64 MiB cap covers C search memory and the packed FFI input/output buffers, not the Python host, source verifier or external control runtimes.

This initial implementation has a weak lower bound while many penalty endpoints remain unresolved. Its correctness tests do not establish that it can meet difficult historical quality targets within a request deadline. The [positive-interference campaign](../frequency_weighted_study/README.md) keeps Siemens development separate from reserved Swisscom/K confirmation.

```sh
python3 -B -m unittest experiments.frequency_weighted.test_engine -q
```

Differential testing compares 1,683 budget decisions over 450 tiny CSPs with exhaustive enumeration of 31,591 assignments. Tests cover signed and multiword frequency positions, all hard predicates, duplicate and self penalties, exact threshold equality, sums above int64, original directed Decimal costs, deadline expiry, invalid schemas and the native workspace cap. The same suite passed AddressSanitizer and UndefinedBehaviorSanitizer. No GPU performance or patent novelty claim is made.
