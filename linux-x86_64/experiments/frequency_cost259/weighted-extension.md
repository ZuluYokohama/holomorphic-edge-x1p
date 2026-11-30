# Positive-interference campaign on independent GSM network models

Current status: the planned two-network confirmation described below completed without a qualifying plan from any of its four methods in either pass. Swisscom and E-Plus K are now exposed for engineering. The original admission and source targets remain preserved. [Completed result](../frequency_repair_study/confirmationreport.md) · [Exposure record](../frequency_search/exposure_registry.json)

The next campaign asks whether a cold solver can produce an assignment meeting an existing independently demonstrated quality level within ten seconds. The data support two held-out operator networks, Swisscom GSM 900 and E-Plus K GSM 1800, with different numbers of sites, carriers, blocked channels and handover constraints. Historical allocations set each quality target and are available only to a reference auditor. The four Siemens scenarios are reserved for development. [COST 259 catalogue and scenario descriptions](https://fap.zib.de/problems/COST259/content.html) · [Pinned positive-cost census](weighted-census.json)

## Physical scope

The publisher identifies Swisscom as a city network with a partial allocation that must be completed. Its 39 fixed carrier frequencies are operational inputs drawn from that original partial allocation. K is a separately contributed dense urban E-Plus network. Its archive arrived after the original COST project. The two operator archives describe distinct network topologies; their city identities and cross-city site coordinates are undisclosed. E-Plus also supplied the earlier Bradford scenarios, so K supplies evidence on another network from a previously represented contributor. Each new holdout network supplies **one** request. Two repeated passes do not create extra topologies. [Swisscom source and submissions](https://fap.zib.de/problems/COST259/scenarios/SWISSCOM_assignments.html) · [K source and submissions](https://fap.zib.de/problems/COST259/scenarios/K_assignments.html)

Siemens separately describes four GSM 900 networks. Each differs in site counts, carrier demand, spectrum and relation structure. The catalogue identifies their common contributor and withholds city names; all four remain in one development group. No Eindhoven-labelled network appears in the pinned 34-file COST inventory. Published FCC, CELAR, GRAPH and Bradford results remain prior evidence. [Corpus provenance](README.md) · [Source-file inventory](sources.json)

## Exact objective and targets

The primary target is the lowest **recomputed** positive interference score among all complete, hard-feasible published assignments for that scenario. It is a certified attainable upper bound. Global optimality remains unknown. The ten-second allowance is frozen before new planner outcomes, given up to 392,498 weighted pairs in the Siemens model and the cost of delivering and verifying large requests. Two paired passes should report time to the first independently checked plan at or below the threshold, per-network coverage, and actual returned score. A timeout leaves threshold feasibility unresolved for that engine.

| Split | Network | Sites / carriers | Valid references / all | Best verified score | Integer budget / units per score | Hard rules / weighted pairs |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Development | Siemens 1 | 179 / 930 | 5 / 5 | 2.20011826 | 220011826 / 10⁸ | 6,039 / 36,745 |
| Development | Siemens 2 | 86 / 977 | 6 / 6 | 14.27367441 | 1427367441 / 10⁸ | 17,761 / 229,105 |
| Development | Siemens 3 | 366 / 1,623 | 5 / 6 | 5.18581317 | 518581317 / 10⁸ | 23,093 / 115,845 |
| Development | Siemens 4 | 276 / 2,785 | 6 / 6 | 77.24646787 | 7724646787 / 10⁸ | 27,964 / 392,498 |
| Confirmation | Swisscom | 87 / 310 | 3 / 5 | 27.211 | 27211 / 10³ | 3,984 / 2,142 |
| Confirmation | E-Plus K | 92 / 267 | 2 / 2 | 0.447226184 | 447226184 / 10⁹ | 1,053 / 20,160 |

All 30 linked reference files remain in the census. Twenty-seven pass the original hard constraints. The Siemens 3 submission with a blocked or unassigned frequency, the Swisscom partial allocation and a Swisscom submission changing a required fixed frequency cannot certify the threshold. The Swisscom and K best certificates were supplied by Glamorgan. Siemens 1, 2 and 4 use the Rome submission and Siemens 3 uses Glamorgan. The census also contains the lower median for descriptive comparison; the primary target always uses the best valid source score.

Each directed `DA` record contributes its co-channel rating at equal frequencies, or its adjacent-channel rating at a gap of one, for every pair of distinct-cell carriers. The source's significance rule removes individual ratings **strictly below** its cutoff before combining directions. Siemens uses 0.001. Swisscom and K use 0.0001. Every rating at the cutoff is retained. The independent oracle also computes the raw, unfiltered sum. All raw scores agree exactly with the prior full source audit. The filtered objective can differ from the rounded label in a contributor's filename or annotation. For example the Siemens 2 Rome assignment recomputes to 14.27367441 under this policy. [Source significance and tolerability thresholds](https://fap.zib.de/problems/COST259/documentation/file_formats-1_0/node5.html) · [Directed relations](https://fap.zib.de/problems/COST259/documentation/file_formats-1_0/node7.html)

The hard rules preserve co-cell and co-site restrictions, source direction, BCCH/TCH order, explicit separation overrides, blocked channels and original fixed values. The maximal tolerable rating creates a hard separation even when an evaluation policy filters out the soft term. A positive adjacent rating is scored independently of a positive co-channel rating. Swisscom contains adjacent-only penalties. The solver must retain their semantics.

## Solver access and independent verification

The candidate sees exactly `domains`, `rules`, `costs` and `budget`. A cost row `[u,v,w0,w1]` adds the nonnegative integer `w0` for equal channels or `w1` for a difference of one. Weighted terms never become hard zero-interference exclusions merely because their weights are positive. The adapter sums opposite directions once per carrier pair. It converts finite decimals to integers using exact integer ratios at a common scale per scenario. The largest sum of all input coefficients is 4,131,566,005,814 for K. All six scenarios fit signed 64-bit arithmetic without dropping or rounding coefficients. The scale, network identifier, filenames, reference-plan checksums and score provenance stay with the recorder. Every solver starts cold. Published Swisscom fixed channels are ordinary input constraints from the original partial assignment. The complete best reference and all other optional channel hints stay outside the solver interface.

`weighted.load_case(name, cache)` and `weighted.build_cases(cache, split)` return the request and recorder oracle. `weighted.check(case, channels)` and `oracle.verify(channels)` return the actual integer filtered score and reject infeasibility or excess cost. `oracle.source_costs(channels)` separately returns raw and filtered integer totals from the directed source rows. The source-replay corpus audit also compares every valid historical plan against the compiled pairwise model, including the plans that exceed the chosen primary budget.

```bash
python3 -B -m experiments.frequency_cost259.audit_weighted --fetch > /tmp/cost259-weighted-census.json
cmp /tmp/cost259-weighted-census.json experiments/frequency_cost259/weighted-census.json
python3 -B -m unittest experiments.frequency_cost259.test_weighted
```

## Commercial evidence boundary

A spectrum-planning vendor can use this campaign to test response time **at the same interference target** on two operationally different network models. Freeze the candidate, strong controls, implementation hashes, common verified startup request, elapsed-time boundary and pass order before calling a planner on either confirmation network. Report each network separately, retain every failed trial and distinguish censored latency bounds from measured completion times. An unanswered request supplies no carrier plan. Two networks can support a scoped evaluation on those two models; wider deployment needs independent buyer-owned inputs and comparable target hardware. The archive permits development and evaluation of frequency-planning methods and excludes other uses. This campaign cannot directly measure field interference, customer throughput, engineer time saved, willingness to pay or paid capacity released. Those require buyer operating data and a separately measured decision workflow. [Publisher use terms](https://fap.zib.de/problems/COST259/content.html) · [Buyer pilot requirements](../frequency_shift/pilot_requirements.md)
