# Radio link frequency assignment

The XCSP3 publisher distributes 69 RLFAP decision instances. They require one frequency per discrete domain, absolute frequency differences equal to a specified distance, and strict minimum separations. CELAR scenarios derive from a single simplified real network. GRAPH scenarios come from a network generator. These historical CSPs support a frequency-planning feasibility test. The published XML has no deployment change event, incumbent plan, retune objective or optimization objective. [XCSP3 series catalogue](https://www.xcsp.org/instances/) · [Original data description](https://miat.inrae.fr/schiex/rlfap.shtml) · [CALMA benchmark history](https://fap.zib.de/problems/)

## Source and rights

`benchmark.py` fetches the 553,468-byte derived XCSP3 archive outside the repository. The SHA-256 is `2d8851aa35f4797ec7053b2bf8fd269e7890911238c33f55baa037adc1a464d9`. Each individual uncompressed source XML has its own hash in `census.json`. The XCSP3 publisher designates derived software and benchmarks as MIT-licensed and its format specification as CC BY-SA 4.0. The archive and upstream original CELAR/GRAPH distributions are separate releases. This adapter reads the XCSP3 distribution. The repository records links and certificate digests for third-party competition outputs, and downloads those outputs to a local cache during certificate replay. [Publisher licence statement](https://www.xcsp.org/) · [Derived benchmark archive](https://www.cril.univ-artois.fr/~lecoutre/seriesSiteXCSP/Rlfap.tgz)

## Frozen admission and split

| Partition | Source | All cases | Independently witnessed | Exact-name published UNSAT | Unlabelled |
| --- | --- | ---: | ---: | ---: | ---: |
| Development | All CELAR scenarios, including thresholds and subinstances | 43 | 7 | 5 | 31 |
| Confirmation | All GRAPH scenarios, including thresholds | 26 | 12 | 0 | 14 |

The development fixture `Rlfap-scen-01` contains 916 variables and 5,548 rules. All CELAR variants share the development partition. GRAPH has 14 base identifiers. Three pairs share exactly the same set of variable pairs appearing in strict separation constraints, yielding 11 distinct base topologies. These pairs are 01/05, 06/07 and 08/11. The twelve positive GRAPH requests cover ten of the eleven topologies. Every threshold or reduced-domain variant stays with its base. Report all requests and measure verified feasible-plan latency on the frozen witnessed stratum. Report deadlines as censored misses at the stated deadline, including when every engine misses. For unknowns a valid plan establishes feasibility, while a timeout leaves status open. Published UNSAT entries are historical solver reports without machine-checked infeasibility certificates in this study. Include per-topology results, since two extra witnessed variants share a topology with another witnessed request.

The witness search was fixed to main-track benchmark lists from XCSP3 competitions 2017, 2018 and 2019, event IDs 88, 92 and 99. It inspected the first four SAT or OPT result entries in publisher order per non-extension RLFAP result page, including entries marked timeout that still printed a feasible incumbent. This covered 52 benchmark-page entries and 136 traces. `trace_inventory.json` records that bounded search. `census.json` records the earliest passing certificate encountered, preferring an exact-name CSP trace. Some certificates came from historical optimization or threshold variants; each retained assignment independently satisfies the entire pinned target XML. Explicit UNSAT status requires a published exact-name CSP result. Other cases retain an unlabelled status. No current candidate or control was run for admission. This source-conditioned sample favors instances for which historical competitors printed complete, recoverable witnesses. [2017 results](https://www.cril.univ-artois.fr/CompetitionXCSP17/results/benchinfo.php?idev=88) · [2018 results](https://www.cril.univ-artois.fr/XCSP18/results/benchinfo.php?idev=92) · [2019 results](https://www.cril.univ-artois.fr/XCSP19/results/benchinfo.php?idev=99)

## Solver and verifier interfaces

`parse_case(xml)` returns `domains`, `rules`, `prior` and `max_retunes`. Original decimal channel labels span 16–792, with up to 44 distinct values per domain. Domain aliases resolve to original enumerated frequencies. A singleton domain fixes a variable. The parser supports this case and the fixture tests it. This archive contains zero singleton domains. The XML is the authority for constraints and does not import extra obligations from other raw data formats.

Each rule `[u, v, op, t]` uses zero-based source-order variable indices. `eq` means `abs(x[u] - x[v]) == t`. `gt` means `abs(x[u] - x[v]) > t`. The largest case has 5,744 predicates. Explicit expansion of per-rule forbidden pairs can require 4,046,339 rows for `Rlfap-scen-08`. The adapter retains every compact rule. The compatibility prior is the first listed domain value per variable. The cap equals the number of variables. All valid plans receive the same feasibility score, zero.

`build_cases(split='development')` streams `(case, oracle)` in archive-path order, with all requests in the specified partition. The default cache is `~/.cache/nw-engine-pro/rlfap`. `solver_input(case)` returns only the four solver fields. `check(case, channels)` and `oracle.verify(channels)` return zero on valid plans and raise on a violation. The latter implementation binds assignments to the original source names and independently evaluates the strict separation and equality predicates. The recorder can access `oracle.label` separately. Plan values, dataset labels, certificate hashes and source names are withheld from the candidate interface. The release and historical competition results are public.

```bash
python3 -c 'from experiments.frequency_rlfap.benchmark import fetch; fetch()'
python3 -m experiments.frequency_rlfap.certificates
python3 -m unittest experiments.frequency_rlfap.test_benchmark
```

Certificate replay binds older CSP variables by source ID. Array variables in historical COP traces map by source variable order, followed by an independent full domain and rule check against the target XML. Replay also checks SHA-256 of the resulting space-separated channel vector. XML parsing and certificate verification have no solver dependencies. [Example published assignment](https://www.cril.univ-artois.fr/XCSP19/results/trace.php?idev=99&idjob=4386679)
