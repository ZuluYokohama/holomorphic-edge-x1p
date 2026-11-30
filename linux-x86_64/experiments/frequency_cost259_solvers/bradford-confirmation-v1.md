# Bradford confirmation under a two-second deadline

The physical-frequency shift solver returned independently verified, zero-interference allocations for all eight Bradford requests in both passes. Its p95 caller latency was 1,375.51 ms and 1,396.52 ms. Choco returned six of eight plans in each pass. CP-SAT and compact order-encoded SAT returned no timely plans on the primary requests. Every control supplied a valid synthetic warmup in every worker, including replacements.

All three baseline p95 values were right-censored at the two-second cutoff. Under the frozen protocol, the observed candidate times establish **lower bounds of 31.22% and 30.17% on the reduction in caller p95** against the fastest baseline. The true baseline completion times for the missing requests are unknown. With eight requests, nearest-rank p95 is the sample maximum. Both passes used the same eight scenarios on one physical network.

| Solver | Timely verified allocations, pass 1 / 2 | Caller p95, pass 1 / 2 |
| --- | ---: | --- |
| Physical-frequency shift | 8 / 8 | 1,375.51 / 1,396.52 ms |
| Choco 6.0.2 | 6 / 6 | Both censored at 2,000 ms |
| CP-SAT | 0 / 0 | Both censored at 2,000 ms |
| Compact order-encoded SAT | 0 / 0 | Both censored at 2,000 ms |

There were zero invalid allocations, worker errors or false infeasibility reports across all 64 caller trials. The watchdog restarted timed-out workers between requests, with 13 restarts in pass 1 and 12 in pass 2. Shift required zero restarts. The Choco count was two per pass, CP-SAT three and two, and compact SAT eight per pass.

## Per-request caller times

| Published scenario ID | Shift, pass 1 / 2 (ms) | Choco, pass 1 / 2 (ms) |
| --- | ---: | ---: |
| BRADFORD-0-FREE | 588.1 / 560.6 | 1,382.4 / 1,432.4 |
| BRADFORD-0-RACE | 433.6 / 435.2 | 1,099.5 / 1,237.9 |
| BRADFORD_NT-1-FREE | 583.2 / 546.9 | 1,365.1 / 1,250.5 |
| BRADFORD_NT-1-RACE | 536.6 / 469.5 | 1,223.9 / 1,217.9 |
| BRADFORD_NT-2-FREE | 857.4 / 697.8 | 1,736.9 / 1,706.7 |
| BRADFORD_NT-2-RACE | 659.9 / 559.3 | 1,379.7 / 1,355.6 |
| BRADFORD_NT-4-FREE | 1,375.5 / 1,396.5 | Deadline miss / deadline miss |
| BRADFORD_NT-4-RACE | 920.8 / 977.8 | Deadline miss / deadline miss |

## What the caller paid for

The caller started its clock before projecting and serializing the admitted request. Before returning each allocation, it checked the discrete model and independently evaluated the original directed rules and decimal-weight interference. Verified assignments scored exactly zero. Each column below is a separate median across the eight successful Shift requests or the elapsed phase time on the slowest request, BRADFORD_NT-4-FREE. The interval after request send includes worker decoding, conversion to native buffers, native solving, return IPC and candidate decoding.

| Phase (ms) | Median, pass 1 / 2 | Slowest request, pass 1 / 2 |
| --- | ---: | ---: |
| Projection, canonical encoding, hashing and request send | 72.80 / 64.33 | 169.37 / 138.50 |
| Completed send to first decoded candidate | 469.88 / 415.00 | 1,085.99 / 1,124.98 |
| Normalized check | 13.63 / 13.57 | 24.95 / 24.45 |
| Original decimal interference check | 76.34 / 70.78 | 94.90 / 91.44 |
| Final digest and return | 0.29 / 0.22 | 0.30 / 17.16 |

The largest measured candidate workspace was 18,683,544 bytes, comprising 14,359,720 bytes of used C arena and 4,323,824 bytes of FFI buffers. The cap was 67,108,864 bytes. Python workers, cached source inputs, the caller, control solvers and operating-system memory are outside that cap. Cold readiness, including the checked warmup, took 123 / 111 ms for Shift and 891 / 891 ms for Choco in the first fresh worker of each pass. The reported caller times exclude cold readiness, initial source-model compilation and between-request cleanup.

## Scope and replay

The solver, controls, admission rules and threshold were fixed at commit `3dafc4cf439c65d0828e5a2c4826ed92985f70ab` before any Bradford planner ran. All 26 live source hashes matched the published freeze. The [public receipt](runs/bradford-confirmation-v1/manifest.json) has SHA-256 `361036f65575d842d2d6397f95f92108fcf2b38c4923b88d5f52e9d6102c4deb`. Its source archive is byte-identical to the [pre-measurement snapshot](snapshots/bradford-shift-v1.tar.gz), SHA-256 `88cfd38ee35777b4c61f7c2b3a25b94668b0c430c64063f8d678e8b864cfd802`.

The seven public artifacts store hashes, dimensions, status, counters, timings, source code and aggregate results. The 28 verified returns referenced 14 distinct private allocation bodies. The owner's private cache used mode 0700 for its directory and 0600 for allocation files. Full independent replay requires the separately held source and witness caches. These measurements apply to warmed zero-interference feasibility on these eight historical inputs. See the [protocol and reproduction instructions](README.md).

```bash
run_dir="$(realpath experiments/frequency_cost259_solvers/runs/bradford-confirmation-v1)"
source_dir="$(mktemp -d)"
tar -xzf "$run_dir/sources.tar.gz" -C "$source_dir"
(cd "$source_dir" && PYTHONPATH="$source_dir" python3 -B -m experiments.frequency_cost259_solvers.study replay --out "$run_dir" --expected-sha256 361036f65575d842d2d6397f95f92108fcf2b38c4923b88d5f52e9d6102c4deb)
```
