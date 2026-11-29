# Local-to-global boundary map

The experiment extends the solver's Arm D phase-ranking model from its first 16 variables to every variable in a formula. One implementation uses AVX2 on the i7-7700HQ. Another dispatches the same local transform on the GTX 1060 using OpenCL 1.2. Both feed the existing guidance mailbox. The full WCNF verifier checks every credited assignment and computes its exact cost.

## Operator

1. **Assemble the global system.** Clause weights and literal polarities give the real symmetric auxiliary matrix `H` and right-hand side `b` using the original Arm D construction. Its Schur subtraction is `0.0625 I`. The experiment supports 1 through 256 variables. All 96 frozen cases fit.
2. **Restrict to overlapping blocks.** Each eight-variable core includes up to eight neighbors ranked by total absolute coupling to that core. Ties follow global variable ID. Systems of 16 or fewer variables use one block. Let `Rᵢ` select the block, `D = diag(H)^(-1/2)` equilibrate the system, and `W[v] = 1/sqrt(memberships[v])`. The input to a local transform is `Rᵢ W D (b − Hx)`. Overlap weights satisfy `Σᵢ W Rᵢᵀ Rᵢ W = I`.
3. **Apply the local map.** For `Cᵢ = Rᵢ D H D Rᵢᵀ`, the rational function `r(t) = (t+3)/(3t+1)` approximates the inverse square root around one. Two applications approximate the inverse. Each application solves `(I + 0.75 E)y = (I + 0.25 E)v` by fixed-point iteration, where `E = Cᵢ − I`. A measured row-sum bound sets the iteration count. The CPU uses two eight-float AVX2 vectors per row. The GPU uses one 16-lane workgroup per block, a shared local matrix, and a barrier between iterates.
4. **Gather and correct.** Scatter-add local results in fixed block order through `D W Rᵢᵀ`. Recompute the residual against the full original matrix in FP64 until `‖b−Hx‖∞/‖b‖∞ < 10⁻¹²`. For a zero right-hand side the denominator is one. A failed band, capacity or convergence check fails the experimental run.
5. **Publish guidance.** Normalize the solved vector and publish it once. Arm D can use its coordinates to rank free variables that pass the existing confidence filter. Objective costs, feasibility and proof closure come from the solver and its independent exact verifier.

## Measurements

The numerical grid covers the 96 frozen cases with three repeats per configuration. The first-16 tests use the original matrix assembly extracted from the fingerprinted coordinator and its actual F16C/FP32 refinement routine as a reference. The full-system diagonal control runs the same assembly, weights, scatter and FP64 corrections while using the identity as its local map. A second implementation in NumPy reconstructs each full system directly from WCNF, evaluates returned vectors and compares them with a direct FP64 solve.

Operator timing includes assembly, packing, buffer allocation, matrix upload, per-iteration transfers, global correction and device-buffer release. The probe opens one OpenCL context per GPU grid segment and records initialization separately. GPU kernel time comes from device events. Application trials start a fresh process and include context startup. The original reference uses its existing repeated publication loop in the application trials. The full-system variants compute and publish their static vector once.

The solver pilot uses case 01 from each of the 12 family/tier combinations, two rounds, the same instance seed, the same two-second search cap and a rotated order reversed in the second round. Arm D in the original executable is the paired reference. The cap starts at native search origin. The process wall clock also covers initialization, worker joins and post-search witness verification. Every credited improvement is replayed against the complete WCNF file.

[Protocol](protocol.json) · [Numerical measurements](results/numeric/summary.json) · [Paired outcomes](results/verdict/results.json)

## Measured on the i7-7700HQ and GTX 1060

All 1,728 returned vectors passed the independent original-system residual threshold. The largest relative residual was `9.69 × 10⁻¹³` rounded upward. Across full systems the blocks numbered 5–26 per case. CPU and GPU rational solutions differed by at most `5.22 × 10⁻¹⁵` in any coordinate. The measured row sums enclosed all local spectra in `[0.97367, 1.02633]`.

| Variables covered | Operator | Median complete operator time |
|---|---|---:|
| First 16 | Original F16C/FP32 reference | 60.1 µs |
| First 16 | AVX2 rational | 8.0 µs |
| First 16 | OpenCL rational | 203.4 µs |
| All | Diagonal control | 218.5 µs |
| All | AVX2 rational | 257.8 µs |
| All | OpenCL rational | 650.0 µs |

The GPU kernel accounted for a median 41.8 µs per full-system solve. Those solves issued 1,731 dispatches across 288 measurements. The already-open context made the microbenchmark more favorable to the GPU than the fresh-process pilot.

All 96 solver trials found feasible assignments, and replay verified all 1,648 credited improvements. Against the original Arm D, the CPU rational map tied final cost in 23 of 24 pairs and lost one. The GPU rational map and diagonal control tied all 24 pairs each. Every full-system map published after the first feasible witness. CPU guidance updates occurred in 14 of 24 trials for each variant. This pilot supports keeping the map experimental. The same-size AVX2 kernel reduced numerical solve latency, while the longer solver workload showed no paired final-cost gain.

## Build and replay

From this directory on the qualified host, use the Python runtime with NumPy and the frozen root build objects.

```bash
make
python -B study.py replay
```

The focused mailbox check uses a 32-variable example with a known incumbent. It exercises the actual CPU consumer on guidance generated by each backend, including coordinates above the original 16-variable cutoff and a coordinate excluded by the confidence filter.

```bash
make -f checks/Makefile check-guidance
```

The bundled Python on this machine is `/home/jt0/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python`. To run a new study, supply a new output directory.

```bash
python -B study.py run --out ./results-replication
```

The study authenticates the baseline identity and checks the source, build and fixture fingerprints. The experiment has four ordered receipts for inventory, numerical checks, paired trials and the verdict. Inventory records the effective C/OpenCL and Python ASTs and build commands. Mission-Lab validates, plans, runs and replays the inventory. JoVin's HMAC journal binds the new evidence to its own locally anchored run identity. Replay recomputes the numerical and paired summaries and rechecks every credited witness. Retain the corresponding private `.state/` entry and staged Mission-Lab run for authenticated replay.
