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
