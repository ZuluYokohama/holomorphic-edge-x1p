# GRAPH confirmation with four warmed solvers

The native solver missed the same two independently witnessed requests in both passes. Compact SAT and Choco returned verified assignments for all twelve. The native solver failed both the coverage requirement and the frozen p95 threshold in each pass.

| Solver | Verified per pass | Topologies fully covered per pass | Caller p95, passes 1 / 2 (ms) |
| --- | ---: | ---: | ---: |
| Native C | 10/12 | 8/10 | 2,000.00 / 2,000.00 |
| Compact order-encoded SAT | 12/12 | 10/10 | 950.19 / 887.86 |
| Choco 6.0.2 | 12/12 | 10/10 | 1,460.00 / 1,921.20 |
| CP-SAT | 3/12 | 3/10 | 2,000.00 / 2,000.00 |

All twelve primary requests had independent published feasible witnesses before admission. Native returned feasible plans on 83.3% of that set, with two unknowns, zero incorrect witnesses and zero false infeasibility reports in each pass. The 14 unlabelled GRAPH entries remain in the census. This positive-only experiment provides no estimate of specificity on infeasible instances. Every deadline miss contributes two seconds to the latency distribution. After a verified SAT plan in the first pass, one worker failed to acknowledge completion during cleanup and was restarted. Its verified caller return met the deadline.

## Per-topology maximum caller time

Each topology contains one or two witnessed requests. Each cell gives its maximum in pass 1 and pass 2, including deadline misses in both. Related variants share a row.

| GRAPH topology | Requests | Native (ms) | Compact SAT (ms) | Choco (ms) | CP-SAT (ms) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 01+05 | 1 | 11.0 / 10.4 | 143.5 / 130.4 | 8.9 / 11.5 | 2,000.0 / 2,000.0 |
| 02 | 2 | 26.1 / 20.0 | 340.6 / 275.0 | 28.3 / 17.0 | 2,000.0 / 2,000.0 |
| 03 | 1 | 19.4 / 10.6 | 161.8 / 143.3 | 18.8 / 9.5 | 1,077.3 / 1,026.0 |
| 04 | 1 | 2,000.0 / 2,000.0 | 324.0 / 340.8 | 114.6 / 64.2 | 2,000.0 / 2,000.0 |
| 08+11 | 2 | 2,000.0 / 2,000.0 | 534.4 / 642.6 | 1,460.0 / 1,921.2 | 2,000.0 / 2,000.0 |
| 09 | 1 | 79.3 / 53.9 | 950.2 / 887.9 | 96.9 / 103.5 | 2,000.0 / 2,000.0 |
| 10 | 1 | 43.3 / 38.4 | 662.0 / 686.2 | 409.4 / 345.0 | 2,000.0 / 2,000.0 |
| 12 | 1 | 16.6 / 14.5 | 116.8 / 139.0 | 28.3 / 66.0 | 335.4 / 306.7 |
| 13 | 1 | 22.1 / 19.9 | 135.3 / 130.7 | 23.8 / 33.0 | 485.4 / 407.8 |
| 14 | 1 | 51.8 / 52.0 | 753.5 / 756.4 | 44.6 / 60.1 | 2,000.0 / 2,000.0 |

## Per-request caller returns

Each cell gives pass 1 and pass 2 in milliseconds. A deadline miss is shown as `miss` and charged 2,000 ms in p95. The compact SAT tail was `Rlfap-graph-09` in both runs. Native returned a verified plan on that request in 79.29 and 53.86 ms.

| Witnessed GRAPH request | Native (ms) | Compact SAT (ms) | Choco (ms) |
| --- | ---: | ---: | ---: |
| 01 | 10.97 / 10.41 | 143.51 / 130.44 | 8.93 / 11.54 |
| 02 | 26.06 / 19.95 | 340.60 / 274.96 | 28.25 / 17.00 |
| 02-f24 | 14.23 / 11.86 | 138.27 / 142.46 | 16.73 / 13.32 |
| 03 | 19.39 / 10.64 | 161.75 / 143.33 | 18.79 / 9.53 |
| 04 | miss / miss | 324.00 / 340.83 | 114.65 / 64.17 |
| 08 | 36.36 / 40.07 | 507.58 / 642.62 | 29.87 / 54.14 |
| 08-f10 | miss / miss | 534.45 / 497.10 | 1,460.00 / 1,921.20 |
| 09 | 79.29 / 53.86 | 950.19 / 887.86 | 96.92 / 103.46 |
| 10 | 43.34 / 38.39 | 662.01 / 686.23 | 409.38 / 344.98 |
| 12-w0 | 16.62 / 14.47 | 116.76 / 139.00 | 28.33 / 65.95 |
| 13-w0 | 22.10 / 19.94 | 135.29 / 130.73 | 23.77 / 33.01 |
| 14 | 51.76 / 52.01 | 753.55 / 756.39 | 44.61 / 60.15 |

## The two native misses

On `Rlfap-graph-04`, the native solver made 670,001 and 684,489 decisions in the two passes. On `Rlfap-graph-08-f10`, it made 151,784 and 147,635 decisions. Across those four requests it performed 55.1–64.6 million arc revisions. The largest combined used C arena and FFI buffers across all twelve inputs was 4,464,836 bytes against a 67,108,864-byte workspace limit. Both misses returned unknown on deadline. The arena high-water figures exclude the Python worker and operating-system memory.

The [seven-file run bundle](runs/graph-confirmation-choco-v2/manifest.json) has manifest SHA-256 `4a32101062006a146e9c065c88e6f0a436f39f22e521e76b6a9b6b10821cdad8`. The deterministic source archive SHA-256 `8029896f3ba46e6ed4c0f1cd0aa795522507b6b7b78d0f55dea62af62b17bbe2` matches the CELAR development archive byte for byte. All twenty source hashes and the protocol matched before GRAPH was opened. All 96 caller trials and their returned witnesses replayed from the extracted archive using standard-library Python and the [pinned original XML cache](../frequency_rlfap/README.md).

```bash
run_dir="$(realpath experiments/frequency_rlfap_solvers/runs/graph-confirmation-choco-v2)"
source_dir="$(mktemp -d)"
tar -xzf "$run_dir/sources.tar.gz" -C "$source_dir"
(cd "$source_dir" && PYTHONPATH="$source_dir" python3 -B -m experiments.frequency_rlfap_solvers.study replay --out "$run_dir" --expected-sha256 4a32101062006a146e9c065c88e6f0a436f39f22e521e76b6a9b6b10821cdad8)
```
