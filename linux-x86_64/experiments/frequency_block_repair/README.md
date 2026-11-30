# Two-radio frequency repair

This experimental Linux CPU engine solves the same inclusive integer interference-budget requests as the single-radio repair engine. It can change two interacting radios together when changing either one alone would violate a hard separation. For example, two radios constrained to the same channel can shift together. A pair on distinct channels can also exchange them.

The engine uses the frozen Shift hard-feasibility seed and single-radio repair tables. On a single-move dead end, or periodically after twelve moves without a better assignment, it samples pairs linked by a hard rule or penalty. Pair proposals use a separate deterministic random stream. Search can visit up to six anchors with eight partners each per invocation. It checks direct exchanges, common new destinations, and up to twelve alternatives per endpoint. These limits keep each search bounded and can leave feasible assignments undiscovered.

For a proposed move from `(a,b)` to `(x,y)`, the cached hard violations of `(x,b)` and `(a,y)` must all belong to rules on the pair. Each shared rule must accept `(x,y)`. The cost computation first substitutes `x` into the global cost, then substitutes `y` using the second radio's unary table corrected for its neighbor's change from `a` to `x`. This counts every shared penalty row once, including duplicate and reversed rows. Self-penalties stay constant. All objective arithmetic uses unsigned 128-bit integers.

Both radio changes commit as one logical move. Both old labels receive tabu tenure. A forbidden destination can pass only if the full pair beats the best prior score. An interrupted update discards its private scratch, and the last complete hard-feasible incumbent remains available for diagnostic verification. Only an original-domain, rule and budget check can release a plan through the publication callback. When the heuristic cannot meet the threshold it returns `UNKNOWN`. Contradictions established by the hard solver or an unavoidable self-penalty can return `INFEASIBLE`.

```python
from experiments.frequency_block_repair import engine

engine.prepare()
status = engine.solve(request, absolute_monotonic_ns_deadline, publish)
metrics = engine.last_metrics()
```

Set `enable_blocks=False` to use the same binary, hard seed and single-radio search with the pair neighborhood disabled. Both modes accept the same anonymous domain, rule, cost and budget fields. The arena and packed FFI inputs/outputs share a 64 MiB cap. The Python host, receipt storage and independent source checker have separate memory requirements.

## Correctness checks

```sh
python3 -B -m unittest -v experiments.frequency_block_repair.test_engine
```

An independent C oracle enumerated 43,776 joint proposals across 456 feasible starting assignments. It found 23,298 legal joint changes, including 4,494 whose single changes could not pass independently. For every accepted pair, it recomputed the exact global cost and every unary cost and hard-violation count after the move and after its reversal. Of those proposals, 7,338 ended above the unsigned 64-bit limit and 10,558 went uphill. The test passed AddressSanitizer and UndefinedBehaviorSanitizer. The public-interface suite also covers signed labels, a locked exchange, a synchronized shift, threshold-only publication, diagnostic incumbents, resource exhaustion and the shared clock.

## Paired development diagnostic

The frozen protocol covers six previously opened COST259 networks and one ten-second request per mode per network. Modes alternate first position by case. Separate spawned workers load anonymous requests whose hashes match the archived caller runs. Only the recorder loads the source scenario, including the mandatory partial fixed input for Swisscom. The recorder independently scores private incumbents and publishes aggregate costs. An incumbent above the existing budget is a diagnostic result.

To replay, extract the source archive into an empty directory and run the following command from it. Use the pinned local source cache, a new output file and a new private receipt directory outside the extracted source tree.

```sh
python3 -B -m experiments.frequency_block_repair.development_probe \
  --archive /absolute/path/paired-development-v1-source.tar.gz \
  --output /absolute/path/paired-replay.json \
  --private /absolute/path/private-paired-replay
```

[Protocol](protocol.json) · [Frozen source archive](artifacts/paired-development-v1-source.tar.gz)

### Results

Both modes returned `UNKNOWN` on all six original quality budgets. The joint neighborhood lowered the best independently checked cost on four networks and increased it by 2,248 integer units on Siemens 2. Swisscom exhausted its ten seconds during hard-seed search in both modes. The largest combined C arena and packed FFI footprint was 23,339,416 bytes.

| Previously opened network | Disabled best | Enabled best | Original budget | Joint moves committed |
| --- | ---: | ---: | ---: | ---: |
| Siemens 1 | 454,115,933 | 420,576,212 | 220,011,826 | 1,284 |
| Siemens 2 | 1,932,032,285 | 1,932,034,533 | 1,427,367,441 | 124 |
| Siemens 3 | 1,196,045,924 | 1,122,503,309 | 518,581,317 | 439 |
| Siemens 4 | 13,406,517,325 | 13,048,945,695 | 7,724,646,787 | 158 |
| K | 1,112,145,936 | 947,808,683 | 447,226,184 | 1,837 |
| Swisscom | No seed | No seed | 27,211 | 0 |

On K, the enabled incumbent was 14.78% lower than the disabled incumbent and still 111.93% above the original budget. These are one-run development observations. The source recorder and a subsequent independent replay both reconstructed the normalized and raw costs of all ten private incumbents. The twelve rows share one compiled binary, and each normalized payload matched the archived caller input.

[Complete results and receipt hashes](paired-development-v1.json) · [Independent receipt replay](replay.py)
