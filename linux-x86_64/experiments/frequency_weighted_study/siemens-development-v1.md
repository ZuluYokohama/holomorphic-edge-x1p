# Siemens weighted-interference development

Across all four Siemens requests and both passes, the weighted C search, CP-SAT and Choco returned zero verified allocations meeting the archived reference-quality thresholds within ten seconds. Both development gates failed. These results establish no p95 speed advantage. Independent reference allocations demonstrate that every admitted threshold is feasible.

| Solver | Verified by 10 s, pass 1 / 2 | Service outcomes, pass 1 | Service outcomes, pass 2 |
| --- | ---: | --- | --- |
| Weighted C search | 0/4 / 0/4 | 4 unknown | 4 unknown |
| CP-SAT | 0/4 / 0/4 | 1 unknown, 3 watchdog interruptions | 1 unknown, 3 watchdog interruptions |
| Choco 6.0.2 | 0/4 / 0/4 | 3 unknown, 1 worker error | 2 unknown, 2 worker errors |

All controls passed the independently checked, unavoidable-positive-cost warmup in every worker. Choco subsequently encountered three end-of-file errors while waiting for the JVM response. In the first pass, the SIEMENS3 request returned an error after 5.70 s. In the second pass, SIEMENS3 returned an error after 6.69 s and SIEMENS2 after 9.54 s. The receipt retains all three errors. The timing process captured no explicit Java out-of-memory message. The protocol excludes comparator errors from evidence of comparative speed. No arm returned an invalid allocation or reported false infeasibility.

After the frozen comparison, a separate Choco-only diagnostic on the same SIEMENS3 payload reproduced the failure with the original 384 MiB Java heap and ten-second request budget. The JVM exited with status 1 before diagnostic cleanup, after 6.60 s. Its stderr reported a Java heap-space error during construction of a scalar constraint, and its process high-water RSS was 445,816 KiB. This identifies the failure mode on the reproduced SIEMENS3 request. The cause of the SIEMENS2 error was not separately established.

## What the native candidate did within the deadline

| Request | Filtered reference threshold (exact source units) | Decisions, pass 1 / 2 | Hard arc revisions, pass 1 / 2 |
| --- | ---: | ---: | ---: |
| SIEMENS1 | 220,011,826 | 728,381 / 767,170 | 73,140,484 / 77,680,281 |
| SIEMENS2 | 1,427,367,441 | 111,989 / 108,738 | 84,815,044 / 82,294,979 |
| SIEMENS3 | 518,581,317 | 380,800 / 372,187 | 167,751,980 / 163,744,575 |
| SIEMENS4 | 7,724,646,787 | 175,293 / 180,869 | 41,366,526 / 42,675,446 |

One integer objective unit equals 0.00000001 original filtered-interference units on all four inputs. The candidate compares the running cost of fixed pairs to the threshold; its estimates for undecided neighbors order the search. It returned unknown on every request. Its largest reported C arena used plus FFI buffers was 19,943,561 bytes against a 67,108,864-byte limit. These outcomes provide no measured gap to the best known allocation because the solver interface published no above-threshold plans. Nothing in this development run opened Swisscom or E-Plus K to a planner.

## Reproduce the evidence

The [public run manifest](runs/siemens-development-v1/manifest.json) has SHA-256 `270d8844246c8f4fd8b7017e8ee40ac09e1dffcfab0dd376f351bcbbb5b4ef36`. The 42-file source-map SHA-256 is `ec147afa636f3f3b73c638a66bada79529878383f24a3a36f85d5b7acd294d8b`. The [source archive](runs/siemens-development-v1/sources.tar.gz) has SHA-256 `079e8f1d84505c3007b0b41075b7fd404a6ef4c4b85ca7acf24322c6883af188`. All 24 caller trials ran from that extracted archive after the source freeze at commit `810cf4d5c63be3d062723555d0b8bd2c4797577b`. The stored source archive matched the original bytes.

The standard-library replay ran in the isolated extracted tree. It regenerated the four private normalized requests from their pinned source files, checked both schedules and every synthetic warmup, validated the native workspace accounting, and independently reproduced the two failed gates. No primary allocation bodies were generated. The public directory contains seven metadata and source artifacts.

```bash
run_dir="$(realpath experiments/frequency_weighted_study/runs/siemens-development-v1)"
source_dir="$(mktemp -d)"
tar -xzf "$run_dir/sources.tar.gz" -C "$source_dir"
(cd "$source_dir" && PYTHONPATH="$source_dir" python3 -B -m experiments.frequency_weighted_study.study replay --out "$run_dir" --expected-sha256 270d8844246c8f4fd8b7017e8ee40ac09e1dffcfab0dd376f351bcbbb5b4ef36)
```
