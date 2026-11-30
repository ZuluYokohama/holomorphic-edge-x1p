# Hardware and tuple-packing comparison on the 15 exposed FCC regions

**Intersection propagation returned p95 service latencies of 73.774 and 79.194 ms. The fastest control was support-row propagation at 86.976 and 93.398 ms.** The reductions of 15.18% and 15.21% fell short of the registered 25% target. All methods verified 15/15 positive plans within two seconds in each pass, correctly rejected all 15 impossible caps, and returned no invalid plans or worker errors. At the individual-region level, only one of 15 regions met the 25% timing margin against its fastest control in each pass. [Pass 1](runs/historical-v2/run-1.json) · [Pass 2](runs/historical-v2/run-2.json)

| Arm | Positive p95, pass 1 | Positive p95, pass 2 | Realized retunes per pass |
| --- | ---: | ---: | ---: |
| Intersection | 73.774 ms | 79.194 ms | 118 |
| Support-row scan, same binary and packing | 86.976 ms | 93.398 ms | 118 |
| Glucose4 | 92.559 ms | 94.002 ms | 119 |
| CP-SAT | 670.518 ms | 634.020 ms | 118 |

The two native modes returned identical plan hashes, decisions and arc revisions on every positive. Intersection used no more retunes on any case than any control. The peak candidate C arena plus FFI buffer size remained 981,240 bytes. Texas again determined p95. The worker spent 16.06/16.32 ms validating and packing Texas and 32.36/33.71 ms in the native intersection solver. The registered end-to-end clock additionally charged projection, JSON encoding and decoding, hashing, IPC, normalized checks, original FCC checks and return to caller. [Protocol](protocol.json)

## Attribution on Texas

The earlier generic binary had four call sites for the software popcount helper and zero POPCNT instructions. The i7-7700HQ advertised POPCNT on all eight logical CPUs. The guarded build emitted four POPCNT instructions and zero calls to the software helper. All other C source and compiler flags remained identical between binary variants. The effective compiler flags participate in the build-cache key. The packed binding uses a preallocated array of native 32-bit words and an exact 16-byte tuple layout. It preserves the earlier validation and keeps its buffer alive through the C call. [Baseline phase measurements](diagnostics/texas-v1-phases.json)

| CPU and binding | Median validation and packing | Median native time | Median in-process solve return |
| --- | ---: | ---: | ---: |
| Generic, legacy tuple objects | 30.75 ms | 36.48 ms | 68.85 ms |
| Generic, packed array | 14.18 ms | 37.50 ms | 51.91 ms |
| POPCNT, legacy tuple objects | 30.97 ms | 32.38 ms | 65.59 ms |
| POPCNT, packed array | 14.42 ms | 32.62 ms | 47.59 ms |

Each of 12 blocks ran all four cells once in the prespecified order. The table uses the last ten blocks; the receipt retains every observation. All 48 calls returned the same 41-retune Texas plan and deterministic native counters. The medians estimate in-process phase costs. The separately timed full service comparison above determines the engineering verdict. [Factorial receipts, compiler flags and binary hashes](diagnostics/texas-v2-factors.json)

## Reproduction

All 44 measured sources were frozen before the first factor sample. The source inventory SHA-256 is `2734a113aac63c8262dad8ed1da87c9f8fb141a120abea11d6b16fdabc5227c4`, archive SHA-256 is `1c1f28bb95624b78225d0283a34addcaec363a3a3c976f71958a5b8d1f254200`, and the run manifest SHA-256 is `82afa75b6769537827b3e9d00795ac9913bf1d72a8315444bc73bf43a1d92162`. [Measured sources](snapshots/historical-v2.tar.gz) · [Source inventory](snapshots/historical-v2.json) · [Run manifest](runs/historical-v2/manifest.json)

From an extraction of the frozen archive, use the pinned Python dependencies for the full four-arm run. The owner’s original FCC sources and private witness cache are required for independent replay. No prospective FCC region participated.

```sh
python -B -m experiments.frequency_sparse_study.factors \
  --archive /absolute/path/to/historical-v2.tar.gz --output /tmp/texas-factor-repeat.json
python -B -m experiments.frequency_sparse_study.study run --out /tmp/fcc-historical-v2-repeat
python -B -m experiments.frequency_sparse_study.study replay --out /absolute/path/to/runs/historical-v2 \
  --expected-sha256 82afa75b6769537827b3e9d00795ac9913bf1d72a8315444bc73bf43a1d92162
```
