# Edge qualification plan

This plan says what evidence would support calling Holomorphic Edge X1P a highly capable MaxSAT solver for edge devices, and how that evidence is staged. Gates 0–3 are passed (see [PIPELINE_VERDICT.md](PIPELINE_VERDICT.md)). The new gates below use the same receipt chain and the same rules.

## The claim to be earned

> On a consumer Snapdragon X laptop with no network access and at most 64 MiB of solver memory, Holomorphic Edge X1P finds verified weighted MaxSAT solutions that are competitive with the best published solvers on standard industrial benchmarks under the same time limit, using less energy per verified solution.

Each part of that sentence corresponds to one gate.

| Claim fragment | Gate | Status |
| --- | --- | --- |
| verified solutions | 0–3 (independent verifier, receipts) | **pass** |
| CPU+GPU beats CPU alone | 3 (Arm C vs A, 96 synthetic cases) | **pass** on synthetic families |
| NPU contributes | 4 (tri-silicon numerics) | pending |
| competitive with the best published solvers | **5: external baselines** | staged, needs downloads |
| on standard industrial benchmarks | **5** | staged |
| less energy per verified solution | **5** (same meter, same device) | staged |
| edge, not just one laptop | **6: device portability** | not started |
| sustained operation | **7: thermal / battery endurance** | not started |
| small footprint | 0 (64 MiB arena enforced) | **pass**; report the fraction of the benchmark suite that fits |

## Gate 5: external baselines on MaxSAT Evaluation instances

### Benchmarks

Use the MaxSAT Evaluation 2024 weighted tracks: [benchmark page](https://maxsat-evaluations.github.io/2024/benchmarks.html), archives `mse24-anytime-weighted.zip` and `mse24-exact-weighted.zip` from the University of Helsinki. Score anytime results against the official [best known costs](https://github.com/maxsat-evaluations/maxsat-evaluations.github.io/blob/master/2024/results/anytime/best_costs.csv). These sets cover many application domains, including scheduling, timetabling, routing, hardware and software verification, bioinformatics, planning, network design and data analysis. That breadth is what supports a cross-domain claim.

1. **Fit filter.** Parse each instance with `hx1p_wcnf_load` under the 64 MiB arena. Record every instance that does not fit, with the reason. Report the fraction that fits; dropping them silently is not allowed.
2. **Stratified sample.** Choose up to 3 instances per benchmark family from those that fit, using a fixed seed. Freeze the list and hash it into the receipt before any solver runs.
3. **Every family listed.** The report names each family, its domain, how many instances were sampled, and how many were excluded.

### Baselines (same device, same deadline)

| Solver | Role | Source | MSE24 standing |
| --- | --- | --- | --- |
| SPB-MaxSAT-c-FPS | Anytime state of the art | MSE24 solver archive | 1st weighted anytime, 60 s (0.876) |
| NuWLS-c-IBR | Anytime local search | MSE24 solver archive | 0.861 |
| tt-open-wbo-inc | Anytime SAT-based (Glucose variant) | MSE24 solver archive | 0.866 |
| EvalMaxSAT 2024 | Exact core-guided | MSE24 solver archive | top 4 weighted exact |
| RC2 (PySAT) | Widely used reference | PyPI source build | standard academic baseline |
| HiGHS MIP | Industry-standard open MIP | PyPI `win_arm64` wheel | cross-paradigm: MaxSAT as 0/1 ILP |

The MSE solvers target Linux. Build them natively for ARM64 in WSL2 Ubuntu on the same machine. Run Holomorphic Edge natively on Windows. Report the WSL virtualization overhead separately. On the same machine, run one CPU-only solver both natively and under WSL as a calibration pair.

### Protocol

- Deadlines of 60 s and 300 s, matching the MSE anytime tracks. Holomorphic Edge accepts at most 120 s per run (`budget_ms ≤ 120000`), so the 300 s track needs that cap raised and an amendment recorded in the spec.
- Same instance, same seed, same deadline, and alternating order across solvers. Use 3 seeds for stochastic solvers.
- Every solver's final `v` line is replayed through `hhx_wcnf_verify.exe`. A cost that is not verified scores 0.
- Use the official MSE anytime scoring: (best known cost + 1) / (found cost + 1), averaged per instance.
- Energy: the same SYS-rail PDH meter windows as Gate 3, giving joules per verified solution for every solver.
- Report every case where a baseline wins, as Gate 1 and Gate 3 already do for CPU-only wins.

### Pass criteria (fixed before any run)

The gate passes if the evidence is complete and independently verified. **The gate passes whether Holomorphic Edge wins or loses.** The verdict reports the score gap with bootstrap 95% intervals. Being competitive (within the interval of the best baseline on at least one domain group) and being energy-favorable are reported as separate findings. Neither is a precondition of the gate.

### Amendment A1 (2026-11-29): Gate 5a pilot, fixed before any scored run

The full protocol (3 instances × 3 seeds × 8 solvers × 2 deadlines, run one at a time so energy windows stay clean) needs roughly 35 machine-hours. Gate 5a is a pilot with a reduced protocol, so a first result exists sooner. It does not replace Gate 5.

- **Fit filter result:** 181 of 229 MSE24 anytime-weighted instances (79%) load under the 64 MiB arena with the project's own loader. 32 of 36 families have at least one fitting instance. The fully excluded families are MinimumWeightDominatingSet, abstraction-refinement, haplotyping-pedigrees and planning-bnn-inventory. All 48 exclusions are logged with a reason (46 arena limit, 2 over 2 GiB of text).
- **Loader fit is necessary, not sufficient.** The Gate 3 coordinator splits the arena into a 32 MiB host window plus the accelerator and verifier charges, and CDCL workers get bounded sub-arenas. An instance that loads can still stop with `resource_limit`. Those runs score 0. They are not dropped.
- **Sample:** one fitting instance per family, chosen with `random.Random(20261129).choice` over the sorted names. That gives 32 instances. The frozen list `sample.json` has sha256 `91148f6d…a590`.
- **Solvers:** Holomorphic Edge Arm C and Arm A, from the exact scored Gate 3 binaries (kernel sha `c403627…`). SPB-MaxSAT-c-FPS, NuWLS-c-IBR, tt-open-wbo-inc (Glucose 4.1) and EvalMaxSAT 2024 are built from the MSE24 archives for aarch64 in WSL2 with GCC 15.2. RC2 (PySAT, g3) also runs in WSL. HiGHS 1.16.0 runs natively on Windows ARM64, with one relaxation variable per non-unit soft clause, single-threaded.
- **Build patches** (portability only, no algorithmic change):
  - x87 FPU control-word blocks are guarded to x86.
  - `#include <functional>` is added in tt-open-wbo-inc.
  - Bundled x86 objects and libraries are deleted and rebuilt.
  - SCIP is rebuilt from bundled source with `TPI=none`, because tinycthread conflicts with C23 glibc.
- **Deadline:** 60 s wall clock from launch, parse time included, one seed. Baselines get SIGTERM at 60 s with 5 s to print (as in the MSE runsolver). Holomorphic Edge is credited only for witness files written within 60 s of launch.
- **Verification:** every solver's last `o` and `v` lines are replayed through `hhx_wcnf_verify.exe` against the original instance. Anything not verified scores 0.
- **Score:** MSE anytime, (best + 1) / (found + 1). For the one instance with no known best cost (pseudoBoolean), the best verified cost found in this run is used.
- **Energy:** the PDH SYS rail for each job window, gross. A 30 s idle baseline is recorded so net-of-idle joules can also be reported.
- **Disclosed asymmetries:**
  - Holomorphic Edge uses all 8 Oryon cores plus the Adreno GPU, while every baseline is single-threaded. That matches each system's native design, not an equal core count.
  - Baselines run under WSL2. The VM overhead is not subtracted.
- **Order:** solvers are rotated per instance, so no solver always runs first or last in the thermal sequence.

### Amendment A2 (2026-11-30): disclosures added after the Gate 5a run

- **WSL failure.** From the 146th job onward, the WSL2 VM stopped responding: `wsl.exe` returned −1, then each job hit the outer timeout. In total, 66 baseline jobs on instances 19–32 produced no output, while 4 that had already finished normally were kept: tt-open-wbo-inc, EvalMaxSAT and RC2 on instance 19, and RC2 on instance 20. They were moved to `g5a/wsl_broken/`, not deleted, and rerun after a WSL restart. The rerun used the same binaries, budget and verifier. The rotation covered only the five WSL solvers, so their order relative to Holomorphic Edge and HiGHS differs from the original run.
- **Fit-filter flaw.** The fit filter counted the formula once. The separate verifier process holds a second copy, so 6 of the 32 sampled instances cannot run under the 64 MiB cap. They score 0 and stay in the sample. Gate 5 proper will count both copies.
- **r2.1 rows.** The Holomorphic Edge r2.1 rows (Amendment R2) come from a separate 60 s rerun of only the HX arms. That rerun used the same sample, verifier and idle baseline. The rows are reported next to the r1 rows, not in place of them.

## Gate 6: device portability

Qualifying for more than one laptop requires:

| Device class | Representative | Minimum evidence |
| --- | --- | --- |
| Higher-tier Snapdragon X | X1E-78-100 / X Elite | Gate 0 + Gate 3 subset |
| Snapdragon X2 generation | X2 Elite | Gate 0 + Gate 3 subset |
| Android / mobile | Snapdragon 8 Elite (QNN HTP v79, Adreno 8xx) | Port of the CPU and OpenCL paths, Gate 0 |
| Embedded / industrial | Qualcomm Dragonwing (QCS6490 / QCS8550) | Gate 0, memory cap reduced to 32 MiB |
| Non-Qualcomm control | Apple M-series or x86 laptop, CPU-only | Arm A on the same Gate 5 sample, to show what the accelerators add |

## Gate 7: endurance

- **Battery:** 60 minutes of continuous mixed solving on DC power, reporting battery drain, joules per witness and score drift. The Gate 3 controller already detects AC/suspend breaks.
- **Thermal:** a 30-minute soak with per-trial ACPI zone temperature and clock data (already collected). Pass if the score in the final 5 minutes is within the 95% interval of the first 5 minutes.

## Not claimed until these gates pass

- "State of the art", "frontier", or "beats industry solvers": needs Gate 5 results.
- "NPU-accelerated": needs Gate 4 to show a benefit.
- "Runs on edge devices" (plural): needs Gate 6.
