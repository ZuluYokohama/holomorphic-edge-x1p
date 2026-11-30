# Historical television frequency-planning benchmark

The pilot asks how quickly a planner can produce a complete regional frequency assignment after a channel becomes unavailable or a station must move. A qualifying plan meets the same station-specific frequency restrictions, the same FCC interference constraints and the same cap on station retunes for every solver. The historical assignments and pairwise interference constraints come from the FCC. The withdrawal requests, station shortlists and retune limits are experimental scenarios. [FCC constraints and feasibility](https://docs.fcc.gov/public/attachments/DA-14-677A2_Rcd.pdf) · [Post-auction assignments](https://opendata.fcc.gov/Wireless/Post-Auction-Coverage-Baseline-2-0/42c8-wnh4)

## Coverage

The final November 2015 files contain 2,990 station domains and 273,131 grouped directional constraint rows, including same-channel conflicts and separations of one and two channels in both directions. The June 2017 reference CSV contains 2,050 facility IDs. Exactly 2,047 join to the earlier domains. Their published assignment satisfies all domain and pairwise constraints between joined stations. The three unmatched 2017 IDs stay outside this study.

The experiment focuses on regional channel 14–36 planning. Each selected station's pre-event channel is safe against every published possibility at its unmatched neighbors. This conservative condition leaves 677 core candidates. Every matched exterior station stays on its published channel. Each of the 943 stations missing a reference channel can occupy any channel in its original domain for the purpose of checking conflicts with a core station. Verification covers every original interference row touching the core. The certificate describes the modeled local change.

Twelve cores contain 8–32 movable stations each. Their one-hop neighborhoods in the full FCC station conflict graph are disjoint. The four requests from a core share stations and enter the same split. The split, selection seed, withdrawal rules, cap calculation and negative controls were fixed from source topology and published assignments before solver benchmarking. Regions 00, 01, 05 and 09 are development. The remaining eight are confirmation. A preliminary source-only capacity check found that the larger initial region sizes exhausted the disjoint neighborhoods, so the released schedule uses mixed sizes. The frozen protocol SHA-256 is `b3ac665990088aef7f1cd636e94f3153500817ad83dcc5ffd7cf46bb777715f8`. [Protocol](protocol.json)

## Run

Use CPython 3.12 on Linux x86-64. The lock file pins native and Python wheels including OR-Tools, PySAT and their dependencies. The data loader and both checkers use the Python standard library.

```sh
python3.12 -m venv --without-pip ~/.cache/holomorphic-edge/frequency-venv
python3.12 -m pip --python ~/.cache/holomorphic-edge/frequency-venv install --only-binary=:all: --require-hashes -r experiments/frequency_repack/requirements.lock
python3 -m experiments.frequency_repack.benchmark fetch
python3 -m experiments.frequency_repack.benchmark prepare --split development --out /tmp/fcc-repack-development
~/.cache/holomorphic-edge/frequency-venv/bin/python -B -m unittest experiments.frequency_repack.test_frequency_repack
```

Run the commands from the workspace root. The default input cache is `~/.cache/holomorphic-edge/fcc-repack-v1`. Fetch verifies the source hashes before replacing a cached file. Preparing cases and replaying a verified cache are offline operations. The development directory contains 16 reproducible normalized requests.

## Verification and controls

`benchmark.build_cases(cache, split)` returns a request and a separate source verifier for each case. Hand only `benchmark.solver_input(case)` to an engine. Its opaque ID identifies the serialized request without revealing its experimental label. A request carries ordered facility IDs, allowed channels, prior channels, sorted forbidden tuples and an integer retune cap. The output is an integer channel for each facility in that order.

`benchmark.check(case, channels)` validates the normalized request. The parent independently calls `oracle.verify(channels)` to recompute retunes and check the actual oriented FCC rows and exterior obligations. Both return the integer retune count or raise `ValueError` for an invalid proposal. Only the timed harness can determine when a checker finished and whether the caller received the result before its deadline.

The three controls follow `solve(case, deadline_ns, publish)`. Greedy repair starts from the historical channels, prioritizes the most constrained unassigned station, ejects conflicts, and varies ties on subsequent attempts. CP-SAT uses finite integer domains, forbidden pair tables and an explicit change budget. The direct SAT control uses one Boolean per candidate channel, sequential cardinality constraints for station choice and the retune budget, and the single-threaded Glucose 4.1 engine through PySAT. Each uses request-local state. Warm the chosen runtime with `controls.preload(name)`. Published candidates pass through the same external verifier. The FCC's SATFC service addresses station-domain feasibility. The measured SAT control directly encodes this pilot's additional cardinality constraint. [SATFC problem definition](https://www.cs.ubc.ca/labs/algorithms/Projects/SATFC/papers/satfc_benchmark.pdf)

## Sources and reuse

The FCC identifies the 2017 reference data as **Public Domain U.S. Government**. The November 2015 federal notice identifies the final constraint files for repacking, and the agency's technical appendix describes using these data in third-party planning software. The final constraints ZIP contains two CSVs and no separate license text. Retain the agency references and the origin of each input in downstream releases. [Final constraint notice](https://www.govinfo.gov/content/pkg/FR-2015-11-20/html/2015-29792.htm) · [Constraint archive](https://data.fcc.gov/download/incentive-auctions/Constraint_Files/) · [Reference dataset and reuse designation](https://opendata.fcc.gov/Wireless/Post-Auction-Coverage-Baseline-2-0/42c8-wnh4)

| Input | SHA-256 |
| --- | --- |
| Updated Final Constraints (Nov 2015).zip | `9ce1a937b947fb784f12732f56fd2b2283dd02999174ba06955e1b3a96d9eb14` |
| Domain.csv member | `a27d424585b66fe3941c1dcca41caff41bbe9862ec16202bcb1288470670386c` |
| Interference_Paired.csv member | `6ecd6cf78a56720ae65409e931a7bca7ba5bf9942a610dd564fd3f6057499078` |
| Post Auction Coverage Baseline 2.0 CSV | `fa19063e8b9ee7062020371f24c7112d613069ee4d495479221705739f03da74` |

OR-Tools is licensed under Apache 2.0. PySAT is distributed under MIT, and its bundled SAT engines retain their upstream notices. This control selects the sequential Glucose engine. The dependency installer obtains the pinned wheels from PyPI. [OR-Tools license](https://github.com/google/or-tools/blob/stable/LICENSE) · [PySAT license](https://github.com/pysathq/pysat/blob/master/LICENSE.txt) · [Glucose authors and distributions](https://www.labri.fr/perso/lsimon/glucose/)
