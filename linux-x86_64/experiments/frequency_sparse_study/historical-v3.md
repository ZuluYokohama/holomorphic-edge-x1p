# Typed requests and cached branch scores on historical FCC regions

**Intersection propagation returned p95 service latencies of 49.630 and 48.416 ms, 20.09% and 21.73% lower than the fastest control. Both passes missed the 25% engineering target.** The strongest control used the same typed frame, native binary and branch-score cache. Each of the four arms verified all 15 positive plans within two seconds and correctly rejected all 15 impossible caps in each pass. There were zero invalid plans, worker errors or false infeasibility reports. Two of 15 individual regions met the 25% latency margin against their fastest control in each pass. [Pass 1](runs/historical-v3/run-1.json) · [Pass 2](runs/historical-v3/run-2.json)

| Arm | Pass 1 p95 | Pass 2 p95 | Realized retunes per pass |
| --- | ---: | ---: | ---: |
| Native intersection | 49.630 ms | 48.416 ms | 118 |
| Native support-row scan | 62.106 ms | 61.859 ms | 118 |
| Glucose4 | 93.069 ms | 88.619 ms | 119 |
| CP-SAT | 530.684 ms | 529.089 ms | 118 |

The two native arms returned identical witness hashes, decision counts and arc revisions on every positive request. Intersection used no more retunes than any comparator on any matched case. Texas again supplied the slowest positive. The candidate used 662,576 bytes of C arena plus 331,940 bytes for the entire received frame and C output array on Texas. The 994,516-byte sum excludes the parent process, Python object overhead, published witness lists, and external comparators’ own model representations. [Source freeze](snapshots/historical-v3.json)

## What changed in a matched Texas request

Twelve blocks crossed JSON versus binary transport with the branch-score cache disabled versus enabled. All 48 paid caller requests returned the same independently verified 41-retune witness after 3,896 decisions and 1,073,905 arc revisions. The table gives medians over the final ten blocks; the receipt includes the first two. The first column of timings includes projection, encoding, hashing and delivery. Worker input time covers validation plus packing or direct native binding. End-to-end return also includes worker decoding, search, witness delivery and both checkers. [Factorial receipts](diagnostics/texas-v3-factors.json)

| Transport and cache | Send | Worker input | Native solve | Actual caller return |
| --- | ---: | ---: | ---: | ---: |
| JSON, off | 7.67 ms | 11.65 ms | 28.39 ms | 57.95 ms |
| JSON, on | 7.43 ms | 11.72 ms | 27.67 ms | 56.36 ms |
| Binary, off | 13.93 ms | 2.93 ms | 28.80 ms | 48.31 ms |
| Binary, on | 13.90 ms | 2.94 ms | 28.43 ms | 48.11 ms |

The Texas binary frame was **331,536 bytes**, versus **285,857 bytes** for the canonical JSON model. Its benefit came from removing JSON decoding and a second packed tuple buffer in the native worker. With the cache on, median actual return fell by 8.24 ms compared with JSON. The cache reduced the number of neighbor-support counts from 225,706 to 116,372, with 2,983 score reuses. Its median gain within the binary pair was 0.20 ms. These two changes had different effects on caller time.

## Timing, memory and replay

The caller builds and hashes a versioned little-endian frame and writes it over a local socket under one absolute deadline. The worker reads directly into an exclusively owned bytearray. Checked offsets, channel labels, priors and forbidden tuples become ctypes views over those same bytes. CP-SAT and Glucose4 materialize exactly the same five semantic fields during their paid request. The caller supplies the original FCC region and case IDs only to its admission and verification code. A canonical hash of the five-field model links replay to the original source; each receipt also records the hash and byte length of the actual wire body. [Frame format and validation](../frequency_sparse_frame/codec.py) · [Study protocol](protocol.json)

A branch frame caches least-constraining-value scores after the first non-prior choice. On return from a child, the existing trail restores the parent domains. A descendant cannot select its ancestor’s already-assigned variable, so the cached score segment remains valid until that frame is popped. Reusing the scores preserves the original prior-first ordering and tie breaks.

The 50-file source inventory SHA-256 is `246aae4806e9aba5d932402a019167d2519738c6d429d66eae82aaa8af50ddde`. Its 99,771-byte archive SHA-256 is `c354ac37eec148aa6e0c60b094b158a2bb9c3afe037b3b20789115f2f7e35d41`; the full run manifest SHA-256 is `8a01da6843f49a52ebfcb69e50c0c237d85446901dd51aae79fb0bd92c4319f3`. The 19 tests cover exhaustive search and arc checks, malformed frames, physical alignment, expired and stalled requests, fresh-worker recovery, buffer aliasing, branch restoration and all four warmed services. No prospective network was admitted. [Measured source archive](snapshots/historical-v3.tar.gz) · [Run manifest](runs/historical-v3/manifest.json)

From a fresh archive extraction, use the pinned solver environment for the full comparison and the original FCC and private witness caches for replay.

```sh
python -B -m unittest experiments.frequency_sparse.test_engine experiments.frequency_sparse_frame.test_codec \
  experiments.frequency_sparse_study.test_frame experiments.frequency_sparse_study.test_study
python -B -m experiments.frequency_sparse_study.frame_factors \
  --archive /absolute/path/to/historical-v3.tar.gz --output /tmp/texas-frame-repeat.json
python -B -m experiments.frequency_sparse_study.study run --out /tmp/fcc-historical-v3-repeat
python -B -m experiments.frequency_sparse_study.study replay --out /absolute/path/to/runs/historical-v3 \
  --expected-sha256 8a01da6843f49a52ebfcb69e50c0c237d85446901dd51aae79fb0bd92c4319f3
```
