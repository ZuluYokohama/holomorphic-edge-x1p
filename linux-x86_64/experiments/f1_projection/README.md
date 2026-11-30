# F1 coloring seeds on the GTX 1060

This Linux experiment asks whether the existing OpenCL swarm can improve a feasible three-coloring on the original weighted MaxSAT objective. Every solver receives the same frozen WCNF and fixture seed. Each request has two seconds on the caller's monotonic clock, from reading its input through checking and returning its answer.

The completed 96-request study found a strict CPU improvement on every seed and no strict GPU improvement. All requests returned inside two seconds. Replay checked 120 witness events against the original formulas in a separate verifier process.

| Arm | Timely feasible / 24 | Strict improvements over seed | Median caller time |
| --- | --- | --- | --- |
| Unseeded GPU | 0 | — | 1,893.750 ms |
| DSATUR | 24 | — | 2.856 ms |
| Seed + CPU | 24 | 24 | 1,289.187 ms |
| Seed + GPU | 24 | 0 | 1,896.505 ms |

The median per-case CPU cost reduction was 47.99%. All 4,032 completed unseeded GPU chains stagnated at step 48. Of the 904 completed seeded chains, 226 used the reverse seed and 226 produced host-verified candidates. Every elected GPU candidate repeated the seed. These measurements favor investigating the GPU proposal and neighborhood logic before increasing its execution budget. The formulas had already been explored, so independent channel-planning data are required for commercial qualification.

The first-cycle correction also records that the Linux reverse-incumbent callback is polled on the first finite batch. The loop increments its slice counter before testing it. Earlier inspection had inferred that a separate first-batch injection was required. This study uses the existing callback and measures actual seed use.

## Measured result

The CPU solver strictly reduced the seed’s soft cost on **24 of 24** formulas, with a median per-formula reduction of **47.99%**. The seeded GPU returned the original DSATUR bit string on every formula. The unseeded GPU completed 4,032 chains and produced zero verified witnesses.

| Arm | Verified answer within 2 s | Strict improvements over seed | Median caller return |
| --- | ---: | ---: | ---: |
| Unseeded GPU | 0/24 | — | 1,893.750 ms |
| DSATUR | 24/24 | — | 2.856 ms |
| Seed + CPU | 24/24 | 24/24 | 1,289.187 ms |
| Seed + GPU | 24/24 | 0/24 | 1,896.505 ms |

All 96 calls returned within two seconds. The longest took 1,930.613 ms. Each of the 4,032 completed unseeded chains met the kernel’s step-48 stagnation test. In the seeded arm 226 of 904 completed chains used the reverse seed, and the host verified 226 chain candidates. Replaying the 24 elected GPU assignments confirmed exact bit-for-bit equality with their input seeds. Seventeen seeded CPU runs reported reaching a search resource limit. The study measures feasible cost, and makes no claim of optimality.

The run used one GTX 1060 with NVIDIA driver 580.178.04, GCC 15.2.0 and Python 3.14.4. Replay checked all 96 trial records and all 120 captured witnesses. The archive SHA-256 is `84c0656ea776969aae153fdf149aab052c207b8f171892fd7f9812beceb3874d`. [Case-level results and full assignments](results/frozen24.json) · [Checksum](results/frozen24.sha256)

## Four paired controls

| Arm | Operation |
| --- | --- |
| Unseeded GPU | Run the existing segmented OpenCL kernel on the original WCNF with its normal chain initialization. |
| DSATUR | Derive the color graph from hard clauses. Select the uncolored vertex with the most distinct neighboring colors, then highest degree, then lowest vertex ID. Assign the smallest available color. Recheck all hard clauses, compute the exact soft cost and submit the witness to the verifier. |
| Seed + CPU | Give the independently verified DSATUR assignment to the existing single-worker CDCL branch-and-bound solver as its starting incumbent. Allow up to 65,536 learned clauses. |
| Seed + GPU | Give the identical verified seed to the existing swarm's reverse-incumbent callback. The kernel seeds every fourth chain. Retain the seed if the GPU offers no strict cost reduction. |

The unit of comparison is one formula. The study visits the 24 previously explored F1 formulas in file-name order and rotates the four arm positions across formulas. Each arm runs once per formula. The solver sees the WCNF text and the case RNG seed. The DSATUR procedure uses the known three-variable color grouping and runs without backtracking. The planted witness files serve no role. This experiment measures the transfer of a known problem-specific coloring heuristic to this kernel. It is exploratory evidence on these fixtures.

The CPU and GPU use fresh native worker processes. The host links the repository's solver and GPU host sources without modifications. The original kernel uses eight chains per batch, 192 steps and 16-step dispatches. GPU arms continue launching batches until the native stop time. CPU search can stop earlier on an internal limit or completion. The host reserves 180 ms of the caller budget for cleanup, candidate transfer and external verification. It starts worker termination with 65 ms remaining if native cleanup takes too long. Any actual caller deadline overrun is counted. Build, dataset fingerprint validation and study-level reporting take place outside per-request timing.

The independent `hhx_wcnf_verify` process receives the original WCNF, a complete assignment and its claimed integer soft cost for the seed and for each returned backend candidate. Candidate checks and the strict-improvement decision appear separately in the per-case results. GPU counters describe completed chains, including multiple chains that return the same answer. Only a GPU candidate with a strictly smaller verified cost than its CPU seed earns improvement credit.

## Reproduce or replay

Use Linux with GCC, AVX2, the NVIDIA OpenCL 1.2 ICD, and the headers documented in the project root. From this directory run the following commands.

```bash
make
python3 -B -m unittest -v test_study
python3 -B study.py replay results/frozen24.json
python3 -B study.py run results/replication.json
```

Replay checks the archive checksum, original WCNF hashes, measured source revisions, frozen schedule, timing records, provenance, summaries and every recorded candidate with the independent WCNF verifier. A new run refuses to overwrite an existing archive. Its device counters and wall-clock observations can vary. The checksum detects changes relative to the supplied digest. The enclosing source commit or an independently retained digest supplies the trust anchor.
