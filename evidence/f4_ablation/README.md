# F4 ablation (pre-registration, results pending)

This ablation asks why HX r2.1 Arm A scores below r1 on the Gate 3 F4 coupled-separator family. That gap is the failed Arm A 30 s cell in [GATE5A_VERDICT.md](../../GATE5A_VERDICT.md).

- **Design, scoring and attribution rule:** these are fixed in the docstring of [tools/f4_ablate.py](tools/f4_ablate.py). The docstring was committed before any results were scored.
- **Switches:** two compile-time switches in `src/hx1p_oryon_cdcl_wmaxsat.c`, `HX1P_ABLATE_NO_RESTART` and `HX1P_ABLATE_NO_REDUCE`. Both default to 0.
- **Binaries:** [tools/build_ablate.py](tools/build_ablate.py) builds the variants with the Gate 3 flags. [binaries.json](binaries.json) lists their hashes. The `base` variant, with both switches at 0, is byte-identical to the r2.1 runner (`aba13c68…`).
- **Runs:** 48 jobs (24 F4 cases at 10 s and at 30 s, Arm A) across 5 versions, 240 runs in total. The run started on 2026-11-30, and its results will be added here when it finishes.
