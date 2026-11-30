# Sparse forbidden-tuple propagation on the 15 exposed FCC historical regions

The typed request and branch-score cache comparison measured 20.09% and 21.73% lower p95 than the fastest control. [Typed request and branch-score results](historical-v3.md)

The earlier hardware and packing comparison measured 15.18% and 15.21% lower p95 against the fastest control across the two passes. [Hardware and tuple-packing results](historical-v2.md)

## Original generic build

**Intersection propagation reduced p95 against the same binary’s support-row scan by 9.9% and 12.1%. It did not reproduce a 25% advantage over the strongest control.** Glucose4 was 5.22 ms slower than intersection propagation on the first pass and 0.88 ms faster on the second. Every arm verified all 15 positive plans within two seconds in each pass. Every arm correctly reported all 15 separately certified impossible caps in each pass. All 240 calls completed without worker errors, invalid proposals or false infeasibility. [Run manifest](runs/historical-v1/manifest.json) · [Original frozen protocol and sources](snapshots/historical-v1.tar.gz)

| Arm | Pass 1 p95 | Pass 2 p95 | Verified positives per pass | Total retunes per pass |
| --- | ---: | ---: | ---: | ---: |
| Native forbidden-column intersection | 99.753 ms | 100.647 ms | 15/15 | 118 |
| Same binary, support-row scan | 110.713 ms | 114.519 ms | 15/15 | 118 |
| OR-Tools CP-SAT | 646.578 ms | 608.863 ms | 15/15 | 118 |
| PySAT Glucose4 with sequential retune counters | 104.968 ms | 99.770 ms | 15/15 | 119 |

At 15 positives, the nearest-rank p95 is the slowest request. Texas determined it in both passes for every arm. The request contained 101 stations and 20,254 forbidden tuples. Every method returned exactly 41 retunes. For intersection propagation, input projection, serialization and request delivery took 13.50/12.52 ms. Delivery to the first candidate took another 83.53/84.60 ms, including worker-side decoding, packing, model construction and search. The two independent verifiers took 2.67/3.44 ms. The receipt does not isolate native search within the worker interval. [Pass 1](runs/historical-v1/run-1.json) · [Pass 2](runs/historical-v1/run-2.json)

The two native modes returned identical plans on every positive and matched on 3,951 decisions and 1,076,903 directed arc revisions per pass. The largest forbidden-row width was three. Intersection propagation skipped 552,545 revisions using the domain-size bound and visited 550,339 remaining columns; the control examined 4,662,787 rows. These counters describe different operations. Peak C arena plus FFI buffer use was 981,240 bytes in both modes. The intersection solutions used no more retunes than any control on any matched case. [Exact operator](../frequency_sparse/README.md)

## Scope and reproduction

This was an engineering comparison on the already exposed April 2017 FCC cases. The 15 historical positives form the speed population. Their paired impossible controls have a cap below the forced-retune floor and contribute only to correctness. The caller sent each solver the same five fields, with dense station indices and without the case ID or published assignment. Both native modes used the same machine-local binary. Each arm passed an independently checked synthetic warmup in each fresh pool. All published primary plans were checked against both the normalized tuples and the original directional FCC rows, including the fixed exterior stations. The prospective independent networks were excluded.

The 43-file source inventory has SHA-256 `34db45d43111e431086e906f9bead61b7b683c85fdecc0aae4d861bddb7ae16a`. The archive SHA-256 is `90f600741822c31a22154d07c86679fb094a0d09d53131a7cd418efe05439758`; the run manifest SHA-256 is `6ed28c00f207b55d189b2335fb949471d95f38092bef5181adc38cff77606801`. The public records contain hashes and measurements; the station plans remain in the owner’s private witness cache. [Source inventory](snapshots/historical-v1.json) · [Measured source archive](snapshots/historical-v1.tar.gz)

Extract the source archive into a fresh directory and use the frequency-study environment with its pinned CP-SAT and PySAT dependencies. The runner uses the historical source cache or a supplied `--cache`. Its witness sidecar lives outside the public output directory.

```sh
python -B -m unittest experiments.frequency_sparse.test_engine experiments.frequency_sparse_study.test_study
python -B -m experiments.frequency_sparse_study.study run --out /tmp/sparse-historical-repeat
python -B -m experiments.frequency_sparse_study.study replay \
  --out /absolute/path/to/runs/historical-v1 \
  --expected-sha256 6ed28c00f207b55d189b2335fb949471d95f38092bef5181adc38cff77606801
```
