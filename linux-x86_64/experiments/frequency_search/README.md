# Checking a changed frequency plan

This study measures the time a caller waits for a complete, independently checked station assignment after a channel change. Every method receives the same prior assignment, new domains, interference pairs and maximum number of station retunes. The commercial target is a 25% reduction in p95 time at equal coverage and verified quality, reproduced in two runs. The [protocol](protocol.json) defines how misses and unsuccessful methods count.

The first candidate uses a bounded search over stations that must abandon their old channels. Each tentative channel can force neighboring stations off their assignments. The search commits its choice on that branch, adds the displaced stations to its work list and backtracks when the retune budget is exhausted. An old assignment that now violates a new interference pair requires a branch on which endpoint will change. A missing answer conveys no certificate of infeasibility.

Prior station-repacking systems already use incremental information, decomposition, local search and SAT portfolios. This experiment tests the cost of following channel-specific conflicts from changed stations under a retune budget. Evidence of a speedup requires a new test against competitive implementations. [SATFC research and benchmarks](https://www.cs.ubc.ca/labs/algorithms/Projects/SATFC/)

## Correctness checks

Run from the Linux source root:

```sh
python3 -B -m unittest discover -s experiments/frequency_search -p test_repair.py -v
```

The tests compare search results with exhaustive enumeration on 160 deterministic tiny instances at every retune cap. They include infeasibility, new conflicts between old channels and a displacement that propagates across multiple stations. These checks establish behavior on those fixtures. Pilot performance is measured separately on the historical FCC workload.

## First development cycle

The two development runs completed 128 caller requests across 16 scenarios and four methods. Bounded repair, greedy repair, CP-SAT and cardinality-encoded SAT each produced a source-verified plan on the same six of twelve non-control requests per run. The exact controls reported the other six infeasible under the modeled event and retune cap. All four predeclared impossible-cap controls were rejected by every method. No invalid result or worker error was recorded.

The primary p95 includes each request that fails to deliver a plan at its full two-second budget. Every method therefore had a p95 of two seconds in both runs. The candidate preserved observed coverage and retune quality and failed the speed gate. Among successful requests alone, repair's median caller times were 2.397 and 2.673 ms; greedy's were 2.247 and 3.089 ms. These conditional timings have six observations per method per run and give no consistent winner.

The case policy had been fixed using source data before engine timing. This cycle exposed that the event generator mixes feasible repairs with genuinely infeasible demand. The next event policy must state the mix before opening a new cohort. These records retain the impossible demand and the failed gate. The eight confirmation regions remain unopened.

The current runner reads a self-contained package lock with wheel hashes. This packaging change gives the live source tree a different fingerprint from the original receipt. Use the archived-source instructions below for the measured first cycle. To run and replay a new replication with the current environment, use the Linux source root.

```sh
python -B -m experiments.frequency_search.study run --split development --out experiments/frequency_search/runs/replication
python -B -m experiments.frequency_search.study replay --out experiments/frequency_search/runs/replication
```

The first cycle also corrected the timer to end when the checked response is delivered to its caller. Worker cleanup is recorded separately and completed between requests. Engine identities are hashes of the request content so the scenario's negative-control label never enters solver input. The recorded source fingerprints and the enclosing Git commit pin those corrections.

## Indexing experiment

A follow-up engineering profile compared building the full station-channel conflict index at request entry with building a station's index only when repair reaches it. Both modes share the same search and passed exhaustive checks at every retune cap on 160 small random fixtures. They produced the same outcomes on all development requests.

The profile alternates the mode order for 20 passes over the same 16 development requests. It includes request copying and original-source verification, runs inside one process and measures early returns on unresolved requests. The 320 observations per mode come from those repeated requests. Its p95 is an instrumentation statistic, separate from the primary caller deadline metric.

| Index construction | Median | p95 |
| --- | --- | --- |
| Full index | 0.745 ms | 2.745 ms |
| Index on demand | 0.735 ms | 4.863 ms |

Repeated scans made on-demand indexing slower in the tail, so the full index remains the candidate's default. The source and individual timings are retained in [the profile](profiles/indexing-development-2.json). Reproduce with `python3 -B -m experiments.frequency_search.compare_indexing` from the Linux source root. No confirmation region was opened by this experiment.

## Historical clearance cycle

The next study used actual FCC pre-auction channels and verified published post-auction assignments. The data builder admitted 15 state regions from source information alone, assigned five to development and reserved ten for confirmation. All methods received the same domain, interference and retune-cap inputs. The protocol selected channel-domain propagation as the candidate before the held-out runs. Its singleton deductions and mandatory-retune floor reduce the pair index before backtracking. [Historical source and boundary assumptions](../frequency_repack_historical/README.md)

| Cohort and run | Propagation p95 | Fastest control p95 | Gate |
| --- | --- | --- | --- |
| Five development states, 1 | 8.243 ms | Greedy, 11.448 ms | Passed development |
| Five development states, 2 | 9.581 ms | Greedy, 12.995 ms | Passed development |
| Ten held-out states, 1 | 350.917 ms | SAT, 84.826 ms | Failed confirmation |
| Ten held-out states, 2 | 383.801 ms | SAT, 96.489 ms | Failed confirmation |

Propagation and SAT returned source-verified plans on all ten held-out clearances and identical retune counts. Both rejected all ten deliberately impossible-cap controls. There were no invalid results, false infeasibility reports, worker errors or worker restarts. Propagation was faster in nine paired states per run. The 101-station Texas request determined p95 in each held-out run. It had 30 forced exits, a cap of 41 retunes and 20,254 retained forbidden pairs. SAT and propagation both returned 41 retunes there. Greedy served nine of the ten clearances and its p95 included a two-second miss. CP-SAT served all ten with p95 around 516 ms.

The development and confirmation source archives were byte-identical, SHA-256 `77ab8a42938339b8cf1bfca6bc61be07c8171f21786f49417b373c22991c1906`. Each contains the exact 14 measured files. Separate extraction and standard-library-only replay reproduced both held-out failures. The development manifest is `c70dfa10c015a8d8d7f8e6ca088833e9a7e23d4fb204d17d14c5608e636e9a15`; confirmation is `7ca85888a1a47bdc64043794d2932051da52f07b144c9baeaed5b59fa29c3d0c`.

This cycle rejected the propagation candidate for the stated speed target. Its ten confirmation states are now exposed for engineering diagnostics. A later candidate requires a fresh qualification population. [Commercial interpretation and prior art](commercial_assessment.md)

### Replaying the first development cycle from its frozen source

[Development source archive](snapshots/development-v1.tar.gz) contains the ten files named and hashed in the original setup record, including the dependency locks in force at measurement. The archive uses sorted member paths, zero timestamps and fixed file modes. Its SHA-256 is `19d58d8298209eb67489537784532bdacb7597b79e7fb5f540a078db387e2e4f`.

From the repository root, extract those revisions into a separate directory. Source-level replay uses Python’s standard library. The fetch command verifies existing cached FCC inputs and retrieves missing files.

```bash
evidence_dir="$(pwd)/experiments/frequency_search"
replay_root="$(mktemp -d)"
(
  cd "$evidence_dir/snapshots" || exit 1
  sha256sum -c <<'DIGEST'
19d58d8298209eb67489537784532bdacb7597b79e7fb5f540a078db387e2e4f  development-v1.tar.gz
DIGEST
) && tar -xzf "$evidence_dir/snapshots/development-v1.tar.gz" -C "$replay_root" &&
(
  cd "$replay_root" || exit 1
  export PYTHONPATH="$replay_root"
  python3 -B -m experiments.frequency_repack.benchmark fetch &&
  python3 -B -m experiments.frequency_search.study replay \
    --out "$evidence_dir/runs/development-v1" \
    --expected-sha256 f65eff39df4a0109aafb5b0d4bf01d558747368bdda8134b21340a500aeeb8b6
)
```
