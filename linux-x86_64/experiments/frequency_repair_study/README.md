# Positive-interference repair on Swisscom and E-Plus K

Both confirmation passes failed on both networks: all 16 primary calls returned `UNKNOWN`, without a target-quality plan, invalid proposal or worker error. These networks are now exposed engineering inputs. [Complete results and replay](confirmationreport.md) · [Exposure record](../frequency_search/exposure_registry.json)

This experiment asks whether bounded local repair meets each network’s best independently verified historical interference budget within ten seconds, and whether it reaches that quality at least 25% faster than the fastest control. The three controls are complete weighted native search v2, single-worker OR-Tools CP-SAT, and single-worker Choco with a 2 GiB maximum JVM heap. The earlier Siemens development trials retained every miss by the two complete native prototypes and local repair. [Frozen protocol](protocol.json)

Two seeded passes admit all four methods on both reserved networks, for 16 primary requests. Each process starts with a synthetic request whose verified filtered cost is positive. The caller measures from input projection through actual return, including serialization, transfer, solver execution and both source and normalized checks. Timeout cleanup and cold initialization have their own clocks. Both native arms report their C arena and foreign-function buffer usage under a 64 MiB limit. The JVM and Python processes have separate memory usage.

Each pass must satisfy the coverage and latency target both across the two requests and independently on each network. With one request per network, its nearest-rank p95 is that single outcome. A miss contributes the ten-second cutoff to the censored statistic. When all control p95 values are censored, a passing candidate supports a lower bound on the speed advantage. The two historical networks provide no measurement of an operator’s implementation cost or realized business value.

## Reproduction

The 51-entry source inventory and deterministic 104,707-byte archive pin the engines, both independent checkers, controls, protocol, source metadata, runner, tests and dependency lock. The archive contains no COST259 model or plan. The source-map SHA-256 is `6a6d729b7b07550227f027b16dce6764dfcb305f74e990f9482e7362c8f29c06`. The archive SHA-256 is `8156af3d2b99cb09cb881c7c6d420be316e931dc5bf162ab84308af33a0ee1f0`. [Source inventory](snapshots/repair-positive-v1.json) · [Source archive](snapshots/repair-positive-v1.tar.gz)

Use the pinned frequency-study Python environment and verify the synthetic four-backend test, including replay from a fresh extraction.

```sh
python -B -m unittest experiments.frequency_repair_study.test_study
```

For the registered confirmation run, use a separately authorized private COST259 cache and a public output directory that does not already exist. The default owner-only witness cache stays outside the repository. The following commands assume the study environment's Python is on the path.

```sh
python -B -m experiments.frequency_repair_study.study run --split confirmation \
  --expected-sources-sha256 6a6d729b7b07550227f027b16dce6764dfcb305f74e990f9482e7362c8f29c06 \
  --out /tmp/repair-positive-confirmation
```

To audit a completed run, extract the source archive to a fresh directory and execute the replay from inside it. Use the independently published run-manifest SHA-256 and the same authorized source and witness caches.

```sh
python -B -m experiments.frequency_repair_study.study replay \
  --expected-sha256 "$PUBLISHED_RUN_MANIFEST_SHA256" --out /tmp/repair-positive-confirmation
```
