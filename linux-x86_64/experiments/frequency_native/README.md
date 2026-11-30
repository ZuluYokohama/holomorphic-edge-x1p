# Native frequency assignment solver

This Linux C11 backend solves the compact RLFAP feasibility request. A domain contains up to 64 distinct signed 32-bit frequency labels. Its bit positions are local to the variable, so labels such as 16 and 792 and differently ordered domains retain their original meanings. Each input rule is `[left, right, "eq" | "gt", distance]` and compares the absolute difference of the two chosen labels with an integer distance.

```python
import time
from experiments.frequency_native import engine

engine.prepare()
case = {"domains": [[16, 792], [792, 16]], "prior": [16, 792],
        "rules": [[0, 1, "eq", 776]], "max_retunes": 2}
plans = []
status = engine.solve(case, time.monotonic_ns() + 2_000_000_000, plans.append)
counters = engine.last_metrics()
```

Preparation invokes the system C compiler and loads the shared object. The machine-local cache key includes the C source, compiler identity, flags and machine architecture. The worker must finish preparation before it admits timed requests. Input validation, packing, compatibility tables, propagation, search, and decoding of original labels all run inside the supplied deadline. Caller-side verification, delivery and any hard wall-clock cutoff belong to the request harness.

For each rule the C engine builds value-support masks in both directions. AC-3 enqueues affected arcs after each domain reduction. Complete depth-first search selects the smallest remaining non-singleton domain, breaks ties by constraint degree, and tries values with more neighbor support first. An explicit frame stack and reversible domain trail avoid recursive descent and full-state copies. A self-rule is evaluated against distance zero. All duplicate rules are retained.

Results are `FEASIBLE` with a delivered proposal, `INFEASIBLE` after a contradiction or exhaustive search, `UNKNOWN` on deadline expiry, `RESOURCE_LIMIT` when local representation or memory limits are exceeded, or `INVALID` for malformed or unsupported requests. The engine accepts neutral retune caps at least as large as the number of variables. A tighter cap requires a solver that models retunes. A prior vector of the correct shape is required.

## Memory and counters

`workspace_limit_bytes` is at most 64 MiB per call. The wrapper charges its packed ctypes inputs and output vector as `ffi_buffer_bytes`; the remainder is the C arena allowance, `arena_limit_bytes`. The engine reserves a single arena and reports the number of bytes used, including internal alignment, as `arena_used_bytes`. This accounting excludes the caller's request, interpreter, shared-library runtime, transient Python conversions, and delivered Python plan. The C search loop allocates no further heap memory. Per-thread `last_metrics()` also reports attempted branch decisions and individual directed arc revisions, and is populated before invoking the caller’s proposal callback.

## Verification

```sh
/usr/bin/python3 -B -m unittest -v experiments.frequency_native.test_engine
```

The five test methods include 309 tiny systems compared against direct enumeration, as well as malformed requests, non-neutral caps, expiry, bounded allocation and callback behavior. The same suite passed with GCC AddressSanitizer and UndefinedBehaviorSanitizer enabled. During implementation a single development smoke run on Rlfap-scen-01 returned an assignment independently accepted by the original XML verifier for all 916 variables and 5,548 constraints. Timing comparisons belong in the frozen caller benchmark.
