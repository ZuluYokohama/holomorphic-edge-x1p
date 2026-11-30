# COST 259 GSM zero-interference evaluation

The COST 259 archive publishes GSM network scenarios and channel assignments supplied by independent planning groups. This benchmark asks for a complete assignment with zero total raw predicted downlink interference on scenarios for which a published assignment demonstrably attains zero. The source defines total interference by summing the directed co-channel and adjacent-channel ratings over carrier pairs. A valid positive-cost assignment remains a positive-cost result in the census. [Scenario catalogue, results and permitted uses](https://fap.zib.de/problems/COST259/content.html) · [Scenario and assignment format](https://fap.zib.de/problems/COST259/documentation/file_formats-1_0/index.html)

## Source-only admission

The catalogue describes 32 main scenarios. It also links the pedagogical Tiny instance and the additional K network. Its historical results paragraph mentions 115 assignments. The 34 linked scenario pages contain 154 distinct assignment files at this snapshot. `sources.json` records URLs relative to the catalogue directory, source file hashes and the 34 individual scenario-page hashes. The index HTML SHA-256 is `6b4ec0fc6ccebeb2fcd1aaf1da212f6cc1cfda3ae41d3283385edcd0834d4e3c`.

The census covers every linked assignment. Exact decimal sums from the original directional interference ratings yielded 32 complete zero-cost witnesses, 112 complete positive-cost assignments, and ten invalid, incomplete or malformed submissions. Each of the 32 witnesses also passed all compiled predicates and domain checks. The Tiny example labelled “Feasible” independently reproduces its reported cost of 0.02. One Bradford assignment file ends inside a record and is recorded as malformed. The original Swisscom partial allocation fixes its 39 published immutable carriers for every completed Swisscom plan. In Tiny the original and feasible files are separate illustrative allocations. Zero-cost status depends on evaluating the full assignment, independent of the text accompanying it. [Tiny assignments](https://fap.zib.de/problems/COST259/scenarios/TINY_assignments.html) · [Swisscom assignments](https://fap.zib.de/problems/COST259/scenarios/SWISSCOM_assignments.html)

| Reserved Bradford request | Carriers | Pairwise rules | JSON bytes | Estimated combined native workspace bytes |
| --- | ---: | ---: | ---: | ---: |
| 0 FREE | 1,886 | 100,391 | 2,354,647 | 9,598,202 |
| 0 RACE | 1,886 | 80,748 | 2,001,633 | 8,301,748 |
| NT 1 FREE | 1,971 | 109,098 | 2,540,473 | 10,306,788 |
| NT 1 RACE | 1,971 | 87,384 | 2,148,593 | 8,873,664 |
| NT 2 FREE | 2,214 | 138,453 | 3,153,726 | 12,627,222 |
| NT 2 RACE | 2,214 | 110,256 | 2,641,188 | 10,766,204 |
| NT 4 FREE | 2,775 | 216,820 | 4,773,856 | 18,683,544 |
| NT 4 RACE | 2,775 | 173,316 | 3,975,907 | 15,812,280 |

All eight qualifying requests are variations on **one Bradford network**. They vary the propagation model or offered load. The whole Bradford group is reserved for external confirmation. The four Siemens networks are grouped conservatively by provider. Swisscom and K are separate source groups. Tiny is reserved for development of the adapter. The other groups currently have zero independently witnessed zero-cost cases. Thus these eight requests measure performance across scenarios on one external network. They cannot support a claim spanning eight independent deployments. [Bradford scenario definitions](https://fap.zib.de/problems/COST259/content.html#char)

The preflight streams pairwise rules, checks the published witnesses, counts the exact compact JSON bytes, and estimates native workspace from the Linux x86-64 FFI and `frequency_shift` arena layout. Each admitted domain contains 75 channels. Each admitted payload fits the current 64 MiB native workspace estimate. Python JSON objects, parser memory, control-specific allocations, process RSS and solver execution performance require separate measurement. No planner participates in admission or preflight.

## Mathematical model

* A carrier at its cell receives one channel from the source spectrum, respecting global and local blocked channels and any required original Swisscom fixed channel. Explicit carrier demand determines cardinality. Carrier zero is BCCH. The remaining carriers are TCH.
* Co-cell, co-site and directed handover separations retain their source values. An explicit `S` entry overrides the ordinary co-location and handover separation for that ordered source relation. Both directions apply. A directed handover uses the BCCH/TCH roles in sender-to-receiver order. [Source rules](https://fap.zib.de/problems/COST259/documentation/file_formats-1_0/node7.html) · [Carrier roles](https://fap.zib.de/problems/COST259/documentation/file_formats-1_0/node2.html)
* All 34 archived scenarios specify downlink area (`DA`) ratings as their interference metric. The oracle sums the original nonnegative decimal weights at channel differences zero and one. It retains positive ratings below the optional significance threshold. The target is zero raw interference. A zero witness automatically meets any optional nonnegative maximal-tolerable rating limit. The prospective search receives no plan or change-status labels. The fresh-planning capability has a neutral retune cap.
* `gt(t)` requires a channel difference strictly greater than `t`. An adjacent-only positive rating yields `ne(1)`, which permits equal channels and forbids a difference of one. Combining it with an already mandatory nonzero difference yields `gt(1)`. All pair constraints in the eight witnessed requests reduce to `gt`. The parser and compiler retain `ne` for other source scenarios and tests. Some legacy assignment files use `1` as a changeability annotation. This does not alter the integer channel used to evaluate a published plan. [Format and thresholds](https://fap.zib.de/problems/COST259/documentation/file_formats-1_0/node5.html) · [Assignment ordering and flags](https://fap.zib.de/problems/COST259/documentation/file_formats-1_0/node14.html)

## Reproduction and permitted use

The publisher authorizes storage and processing of the scenarios and assignments for developing and evaluating frequency-planning methods and excludes other uses. This repository contains code, source links, hashes, dimensions and aggregate scores. Original inputs, carrier allocations and normalized solver payloads stay in the local cache or in memory. Evaluating algorithms with these public research inputs grants no permission to redistribute the corpus in a commercial product. [Publisher terms](https://fap.zib.de/problems/COST259/content.html)

```bash
python3 -m experiments.frequency_cost259.audit --fetch > /tmp/cost259-census.json
cmp /tmp/cost259-census.json experiments/frequency_cost259/census.json
python3 -m unittest experiments.frequency_cost259.test_benchmark
```

`benchmark.build_cases(split='confirmation')` streams the eight source-witnessed cases with their independent original-cell verifiers. `split='development'` currently yields zero qualified cases. `oracle.label` is `witnessed` and `oracle.group` is `Bradford`. The recorder retains `case['id']`. `solver_input(case)` strips that name and supplies only domains, rules, prior, and neutral cap. Both `check(case, channels)` and `oracle.verify(channels)` return zero on success and raise for violations. `audit.scan(name, cache)` includes every linked plan and its status. `sources.load()` and `benchmark.distance_rules()` expose a streaming transformation for any of the 34 scenarios, including scenarios without a zero witness. A missing zero witness leaves zero-cost feasibility open.
