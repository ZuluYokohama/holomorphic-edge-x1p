# Exact frequency assignments from sparse forbidden tuples

A request specifies a channel domain and prior channel for every station, forbidden pairs of station/channel choices, and a maximum number of retunes. The solver accepts arbitrary signed 32-bit channel labels and up to 64 distinct labels per station. An old channel outside the new domain forces a retune. Domains and pairs can have holes; two channel pairs separated by the same distance can have different compatibility. A diagonal self-tuple removes one channel. A self-tuple containing different channels has no effect.

The C kernel stores one bitset per domain. Each station pair has two directed versions of the same forbidden table. For an arc from U to V, write F(y) for the U values forbidden by V=y. A U value has no support exactly when every remaining V value forbids it. The intersection-mode propagator therefore removes the intersection of F(y) across V's remaining domain. If the number of remaining V values exceeds the largest forbidden row width, every U value has a support and the arc needs no further work. Deduplicating tuples and transposing an input pair preserves both its original channel labels.

The support-row control checks this same table row by row for a remaining allowed V value. Both modes use the same binary, local value numbering, prior-first then least-constraining-value ordering, domain-size/degree branch choice and complete depth-first search. Both track the number of variables whose prior bit has been lost. Exceeding the retune cap proves that branch infeasible. At equality, every remaining available prior must be kept. Backtracking restores both the domain and the retune lower bound.

Preparation builds and loads the native library before admission. Each request includes tuple packing, table construction and search. The native arena and packed foreign-function buffers together stay within 64 MiB; exceeding the bound returns `RESOURCE_LIMIT`. Reaching the deadline returns `UNKNOWN`. A complete plan is independently checked by the calling study.

The sanitizer test checks all 50,176 revisions of all 512 possible 3×3 tables over every nonempty pair of domains and both orientations. It also compares 5,000 complete C solves against enumeration. The Python tests compare both search modes on 4,358 cap queries and cover bit 63, all-forbidden rows, prior loss, empty domains, impossible caps, duplicate or out-of-domain tuples, signed labels, memory limits, and replay of a full caller request.

```sh
python3 -B -m unittest experiments.frequency_sparse.test_engine
```

The engineering study uses the 15 previously examined historical FCC regions and reports the two native modes alongside CP-SAT and Glucose4. [Caller protocol](../frequency_sparse_study/protocol.json)
