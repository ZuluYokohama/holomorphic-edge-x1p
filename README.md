# Holomorphic Edge X1P

Native Windows ARM64 weighted partial MaxSAT research workbench. [The specification](SPEC_HHX_WOA_V1.md) defines the hardware gates and exact evidence requirements.

## Reproduce Gate 0

From an ARM64 PowerShell session in the project root, select a native Python 3.12 and the directory holding a compatible Qualcomm AI Runtime with the signed v73 files.

```powershell
$python = Join-Path $env:APPDATA 'uv\python\cpython-3.12.13-windows-aarch64-none\python.exe'
.\tools\gate0.ps1 -PythonExe $python -QnnRuntime 'C:\path\to\qairt-runtime'
```

The build uses installed VS 2022 ARM64 tools and stages a pinned, bounded set of official QAIRT 2.51 headers. SDK DLLs and the V73 device payload are loaded from the existing runtime. Gate 0 validates the resulting executables with live probes and captures fresh evidence below `mission_lab/runs/`.

The project-local `python -B -m jovin verify` and `replay` commands use the run's `jovin.jsonl` chain with the key and independently stored head. The launcher prints the trust directory. Keep the key private. A local replay checks enrolled source and archived evidence and does not execute the hardware again.

For exact CPU replay, run `build\hx1p_cpu.exe` with a WCNF file, capture its stdout, then run `build\hhx_wcnf_verify.exe` with the original file and captured log. Feasible and optimal CPU runs use exit codes 10 and 30. The independent verifier uses exit 0 for a validated assignment and 42 for a failed check.

## Run the Gate 1 pilot

Pass `-ThroughGate1` to the same launcher. It rebuilds and enrolls the current source, replays the Gate 0 prerequisites, and captures all 240 trials with alternating arm order and the frozen paired seeds. Each trial runs one CPU search portfolio, one finite Adreno chain batch, or the corresponding hybrid. All arms receive the same cutoff for a paired deadline. They can finish early when their configured work is complete.

Four native CPU workers use mask `0x0F`. Adreno, HTP, Oryon refinement, and the independent verifier use `0xF0`. QPC records the CPU launch, actual CDCL entry, accelerator startup, graph finalization, and independently verified witness arrival. Arm D uses FP16 built-in MatMul with a cached padded shape, the QNN HTP performance vote, and a bounded CDCL guidance burst after an Adreno witness passes separate replay.

Each compiled executable is staged once in the shared run `bin` directory. The verdict includes the comparison and CPU-only win ledgers. The package seal binds the report and ZIP to the authenticated receipt head. Use `tools/package_gate0.py --verify-only` with that run and its private replay material to verify the delivered bytes.

## Run Gate 2 from the sealed pilot

Use `tools/gate2.ps1 -PythonExe $python -RunId <gate1-run-id> -Gate1Seal <preserved-Gate1-seal>`. The launcher verifies the passing predecessor, builds the native Gate 2 runner, and appends to the same receipt chain. If the source changed, the chain preserves both source trees under `source-revisions/` and binds their transition to the passing Gate 1 receipt.

Gate 2 compares live Adreno fused and sliced traces, including the 37-lane tail and inactive padding. The runner archives the driver build options, exact per-chain costs, stagnation milestones, guards, and reverse-use flags. The shared `hhx_wcnf_verify.exe` independently replays the credited witnesses and reverse inputs. `MISSION_LAB.seal.json` binds the updated verdict and ZIP to the extended chain head.

## Linux x86-64 qualification

The i7-7700HQ and GTX 1060 port includes the matched solver studies, exact witness verifier, and experimental local-to-global guidance. [Linux source and study results](linux-x86_64/README.md)
