# Holomorphic Edge on Linux

This workspace runs a paired weighted MaxSAT study on the Intel i7-7700HQ and NVIDIA GeForce GTX 1060. NVML reports 3,072 MiB of VRAM. The qualification uses native OpenCL 1.2 dispatch on the GTX, AVX2 FP64 refinement, and F16C binary16 conversion with FP32 Schur accumulation. The original ZIP, its binaries, and its historical results remain in Downloads. The Snapdragon document describes the reference experiment.

## Build and run

The staged Zulu GitHub sources and user-local Ubuntu toolchain are in `.deps/`. The build uses GCC, Make, binutils, Python 3.12, the OpenCL ICD loader, and either the staged headers and Clang 18 or their Ubuntu development packages. The study needs the live NVIDIA OpenCL ICD and AC power. This host uses Ubuntu's Canonical-signed proprietary R580 module. The setup hashes the pinned upstream source files before invoking their code.

From this directory, create a fresh study with:

```bash
python3 -B tools/qualify.py run
```

The command prints the study directory. For the production run started on this machine, the following commands resume an interrupted Gate 3 and replay an existing run, respectively. Run replay after the active gate releases the study lock.

```bash
python3 -B tools/qualify.py run --out mission_lab/gtx1060-production
python3 -B tools/qualify.py replay --out mission_lab/gtx1060-production
```

The initial production run is a transient user service named `hhx-gtx1060-production`. Its live log is available with `journalctl --user -u hhx-gtx1060-production -f`. A failed gate stops progression. A fresh qualification gets a new study directory. Keep the local `.state/` directory, the staged Mission-Lab evidence, the build, and the workspace source together for authenticated replay. The local HMAC keys belong to the operator.

## Evidence

| Stage | What to inspect |
|---|---|
| Setup | Source and executable hashes, Python and Clang AST digests, compiler commands, host identity, and Mission-Lab validate, plan, run, and replay receipts in `setup/`. Upstream repositories and imported blobs are pinned in `oversight/`. |
| Gate 0 | CPU exactness, malformed-witness controls, independent wide-cost verification, guarded allocation, AVX2 residuals against the scalar oracle, F16C instructions, and checked GPU buffer readback. |
| Gate 1 | 240 paired runs across 20 cases, four arms, and 1/5/15-second budgets. Per-trial output includes device dispatch, CPU and Schur activity, verified witness timing, and the independent verifier logs. |
| Gate 2 | Ten fused-versus-partitioned GPU comparisons, covering 192 and 229 chains, full-width costs, the partial tail, stagnation, and reverse incumbents. |
| Gate 3 | A local 30-second CPU calibration per case, the frozen 768-slot schedule, raw sensor samples, a private-key-authenticated trial ledger, live interruption at slot 385, captured witnesses, and paired statistics in `gate3/verdict.json`. |

Arms A through D are CPU-only, GPU-only, CPU plus GPU incumbent sharing, and incumbent sharing with Schur-guided phases. Short runs can close on the CPU before a GPU dispatch finishes. The receipts expose the dispatch count and closure. Objective values use exact two-limb arithmetic, and each credited witness goes through the separate verifier.

Power estimates integrate NVIDIA board-power samples over each eligible trial. The raw records include CPU-package counter readings when accessible. Trials too short to support an estimate, constant sensor readings, and inaccessible meters have explicit coverage reasons. The Snapdragon three-processor comparison is unavailable on this hardware.

The staged Mission-Lab controller audits the build, source, AST, and hardware manifests. JoVin's closed-subset AST checker has positive and negative calibration cases. The native gate controller enforces predecessor receipts and replays WCNF witnesses. The private coding-agent checker, container harness, and HaDukeNN reference graphs have different execution contracts. The production workload executes with this solver's four arms.

## Actual search duration

A budget is a cap. A feasible result can return early without a proof. The frozen trial harness uses the absence of a proof to group its `frontier_full_duration` energy records. For observed duration, use the measured-interval report, which compares each trial's monotonic worker-join time with its budget. It also reports early returns, actual device dispatch counts, and energy coverage by arm. The report replays the authenticated study before calculating results.

```bash
python3 -B analysis/study_results.py --run mission_lab/gtx1060-production --write mission_lab/gtx1060-production/measured-results.json
```

## Local-to-global phase guidance

The [boundary map experiment](experiments/boundary_map/README.md) extends Arm D's small auxiliary system to overlapping blocks over all variables. It includes AVX2 and GTX 1060 implementations, an independent FP64 oracle, and a matched solver pilot with exact witness replay.

The [early-guidance study](experiments/early_guidance/README.md) applies diagonal or rational sign preferences before the first CPU branch. It completed 672 matched trials. The prespecified final-cost comparison on 72 confirmation formulas retained the qualified baseline.

## GitHub snapshot

Run the Linux commands from this directory. The port uses the system OpenCL headers and ICD loader, GCC, GNU Make, Python 3 and Clang 18. The boundary-map numerical reference also uses NumPy. The pinned oversight sources and their notices are staged under `.deps/`.

The branch includes the study inputs, source, protocols, gate reports and both experimental verdicts. The signed raw capture trees, host binaries and operator keys are stored on the qualification host. The authenticated historical replay commands above use that host's evidence. For a fresh baseline on compatible hardware, use `python3 -B tools/qualify.py run` with a new output directory.

## Frequency-planner evolution

Home Wi-Fi Planner 0.1.4 provides a compact accessible Linux workflow for a before/after survey on the same router. When cached neighbor observations are too old, it explains the problem and retries without discarding the baseline. TXT/JSON exports contain aggregates and preserve compatibility. Seventeen tests and two identical Ubuntu package builds passed. The examples are synthetic; modeled overlap changes do not establish throughput gains. [Ubuntu package](desktop/wifi_planner/build/home-wifi-planner_0.1.4_all.deb) · [Desktop usage and QA](desktop/wifi_planner/README.md)

The physical-frequency shift kernel passed the technical pilot gate on eight COST 259 Bradford requests from one network. It returned independently checked zero-cost plans on all eight in both passes, with p95 caller latency 1.376 and 1.397 seconds. All three control tails were right-censored at the two-second cutoff, giving conservative p95 reduction bounds of at least 31.22% and 30.17%. Peak used C arena plus FFI buffers was 18,683,544 bytes under a 64 MiB workspace limit. This result supports that zero-interference feasibility scope. [Frozen protocol and full result](experiments/frequency_cost259_solvers/bradford-confirmation-v1.md) · [Exact operators and tests](experiments/frequency_shift/README.md)

The positive-interference extension adds exact budgets, stronger reversible bounds and a hard-feasible local-repair search. All three prototypes missed the four Siemens development quality targets. A diagnosed Choco heap exhaustion was corrected and its four-case health check recorded zero worker errors. The subsequent frozen comparison on Swisscom and E-Plus K also failed: all four methods returned UNKNOWN on every one of the 16 primary calls. No target-quality plan, invalid proposal or worker error was recorded. Swisscom exhausted repair's hard-feasible seed search; K reached a seed without reaching the quality target. There is no positive-cost speed advantage to claim. Both confirmation networks are now exposed engineering inputs. [Independent confirmation and replay](experiments/frequency_repair_study/confirmationreport.md) · [Repair diagnostics](experiments/frequency_repair/README.md) · [Control correction](experiments/frequency_weighted_study/README.md) · [Exposure record](experiments/frequency_search/exposure_registry.json)

The research preserves preceding failures and corrections. The original GPU repeated coloring seeds, the first propagation kernel missed the FCC tail-latency gate, and the table-based native solver missed two RLFAP GRAPH requests. The replacement shift and interval operators produced the same CELAR plans, decisions and arc revisions while cutting kernel time and arena use. [Evolution results](experiments/frequency_search/README.md) · [GRAPH failure](experiments/frequency_rlfap_solvers/graph-confirmation-choco-v2.md) · [Prior art and commercial scope](experiments/frequency_search/commercial_assessment.md)

Commercial value remains unproven. The paired buyer-pilot evaluator requires actual original-checker receipts, observed work and waiting time, deployment costs and a scoped buyer decision or measured cost recovery. The repository includes templates and synthetic tests; no buyer trial or realized savings has been collected. Research allocations stay in the operator's private cache. [Pilot requirements](experiments/frequency_shift/pilot_requirements.md) · [Measured buyer-trial kit](experiments/frequency_shift/commercial_pilot/README.md)
