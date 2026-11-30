# Physical-frequency shift and interval solver

The Linux C11 backend accepts the same compact RLFAP feasibility input and returns the same statuses as the frozen native solver. Each variable uses one bit per physical frequency, offset by the global minimum label. For frequencies 16 through 792 this requires thirteen 64-bit words per variable. Signed labels and domains with more than 64 members are supported whenever the full physical span fits the workspace.

For an equality constraint of distance `d ≥ 0`, the frequencies supported by domain `V` are `(V << d) | (V >> d)`. The implementation shifts across word boundaries, intersects the result with the other domain, and handles a zero shift without shifting any machine word by 64. For a strict-distance constraint `|x − y| > d`, no value of `y` can support `x` exactly when both extrema of the nonempty domain `V` lie within distance `d` of `x`. The unsupported frequencies form the inclusive interval from `max(V) − d` through `min(V) + d`. An empty interval removes nothing.

The additional rule `[u, v, "ne", d]` forbids only the exact separation `d`. For a given frequency x, a neighbor can be at distance d only at x−d or x+d. A domain containing three or more distinct frequencies therefore always supports x for this rule. For one or two neighbor frequencies, the engine removes their common distance-d positions. A zero distance forbids co-channel operation; a forbidden distance of one still permits a co-channel pair. Negative excluded distances impose no restriction. For negative d, equality is impossible and strict distance is automatically satisfied.

The engine maintains the cardinality and extrema of each domain. On a changed word, it records the original mask on a reversible trail. Each change removes at least one value along the current path, so total original domain cardinality bounds the trail capacity. Branching uses minimum remaining cardinality, highest degree, and the value with the most neighbor support, with ties in the original label order. The arena includes branch alternatives and all search storage. The packed C inputs and output buffer are charged against the same 64 MiB limit. This limit excludes the caller’s Python objects, the interpreter, and code pages. Very wide sparse frequency spans can return RESOURCE_LIMIT before search.

## Run

```python
from time import monotonic_ns
from experiments.frequency_shift import engine

engine.prepare()
case = {"domains": [[-65, 0], [-1, 65]], "rules": [[0, 1, "eq", 64]],
        "prior": [-65, -1], "max_retunes": 2}
plans = []
status = engine.solve(case, monotonic_ns() + 2_000_000_000, plans.append)
metrics = engine.last_metrics()
```

Preparation compiles and loads the shared library before admission. A tighter-than-neutral retune cap returns INVALID. A caller needing a strict delivery deadline must independently verify a returned plan and time its arrival.

## Opened CELAR development comparison

The paired run used the seven previously witnessed CELAR development cases, four rounds per case, and alternated the arm order. Each arm used one CPU. One path timed both C engines on identical prepacked input buffers. The second timed their standard Python adapters and recorded independent normalized and XML verification after each proposal. The deadline was two seconds per request. Numbers below are ratios of baseline to shift time: each case contributes the median of its four rounds, and each of the seven cases has equal weight.

| Quantity | Median ratio across cases | Range across cases |
| --- | ---: | ---: |
| C solver time, identical prepacked input | 6.27× | 2.29–7.70× |
| Python adapter solver time | 2.10× | 1.83–2.14× |
| Python adapter through independent verification | 2.00× | 1.77–2.03× |
| Native arena bytes used | 4.13× | 3.91–4.50× |

All 112 calls returned a plan that passed both checks within the deadline. Plan digests, decisions and arc revisions matched in all 56 pairs. On the 916-variable Rlfap-scen-01 instance, median prepacked C time fell from 22.78 to 4.03 ms, and native arena use fell from 4,400,928 to 1,080,104 bytes. The comparison covers these already-opened cases on one host. It supplies engineering evidence about the replacement operator; it supplies no new held-out or commercial performance evidence.

```sh
/usr/bin/python3 -B -m unittest -v experiments.frequency_shift.test_engine
/usr/bin/python3 -B -m experiments.frequency_shift.ablation > /tmp/celar-shift-ablation.json
```

The suite compares 1,676 tiny systems with direct enumeration, including signed labels, strict and equal distances, exact distance exclusions, a 75-label domain covering 762–836, distances crossing word boundaries, self constraints, duplicate constraints, wide domains, and backtracking. It separately covers deadline, invalid-input and workspace-limit cases. The seven CELAR timing cases contain equality and strict-distance rules. The new exact-exclusion rule is validated on the synthetic tests. The recorded trial rows in [celar-ablation.json](celar-ablation.json) include code and archive hashes, counters, plan digests and timings.
