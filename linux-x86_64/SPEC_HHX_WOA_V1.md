# Holomorphic Edge X1P

## Native platform and limits

The reference target is the ASUS Zenbook A14 UX3407QA `LAPTOP-BROEIMP9` with the Snapdragon X Plus X1P-42-100, Oryon, Adreno X1-45, and Hexagon v73. Build C11 with native MSVC `/W4 /WX /O2 /fp:strict`. Require `_M_ARM64` and PE machine `0xAA64`. Use `__declspec(align(64))`, `__restrict`, and the installed ARM64 NEON intrinsics. Inspect the emitted FP64 SIMD instructions and compare the numerical output against an independent scalar oracle.

Keep the project below 4,000,000,000 bytes, including build, study, and evidence files. Solver-owned buffers, padding, and guards count against the single 64 MiB arena. Record working set from `GetProcessMemoryInfo` separately so driver and process overhead remains visible. Keep the HaDukeNN and Zulu workspaces read-only. Use native Windows execution throughout.

## Exact solver and independent replay

Parse headerless and legacy WCNF. Apply hard unit propagation before building the active graph. The Oryon CPU reference uses watched literals, first-UIP learning, a VSIDS heap, phase saving, and exact branch-and-bound. Keep decimal objective values exact using two unsigned 64-bit limbs. A standalone verifier consumes the original instance and a full solver witness, returning 42 for malformed or incorrect evidence. Witness verification establishes feasibility and exact cost. Optimum and UNSAT controls use independent exhaustive enumeration on bounded fixtures.

## Accelerator contracts

- Allocate Adreno dispatch buffers with `CL_MEM_READ_WRITE | CL_MEM_ALLOC_HOST_PTR` (17). Use ping-pong batch slices. Finish each `CL_MAP_WRITE` and unmap before submitting the device work. Wait for completion before the `CL_MAP_READ` and unmap. Archive the flags and ordering in Gate 0 and Gate 2 evidence. Require device-specific evidence for physical zero-copy claims.
- Keep `batch_stride` in address calculations. Seed SplitMix64 from the global chain ID and coordinate. Reduce immutable per-chain results by exact full cost and global chain ID on the host, including costs at or above `2^44`. Compare the same chain IDs across the fused and partitioned `192` and `229` controls. Use step 32 as the stagnation reference and test strikes at steps 40 and 48.
- Apply symmetric FP64 diagonal equilibration before packing the `2s × 2k` Schur tiles for FP16 HTP and Adreno MatMul at weight ratios `10^3` and `10^6`. Reject nonfinite values and magnitudes above 65,504 before converting to FP16. Unscale on Oryon in FP64 and independently recompute the residual against the original system. Require explicit Jacobi fallback status.
- Start CPU search independently of GPU and HTP initialization. Publish completed, verified incumbents in both directions with release/acquire ordering. Gate partial guidance on confidence ≥ 0.80 and at most 10% of genuinely free variables. Withhold guidance when the accelerator has no verified incumbent.

## Acceptance and evidence

| Gate | Required evidence |
| --- | --- |
| 0 | Exact cost `18446744073709551622`, at least 24 rejection controls, CPU UNSAT and five wide-weight optima against enumeration, separate-process replay, NEON residual below `1e-12`, guard and cap checks, live Adreno map/device/read control, and live HTP backend/device/context initialization. |
| 1 | Twenty frozen cases at 1, 5, and 15 seconds across CPU-only, Adreno-only, PI with reverse publication, and PI + PG with HTP Schur. Verify the scheduling dependency, credited witnesses, and all paired CPU-only wins. |
| 2 | Live Adreno paired dispatches of 192 versus `3 × 64` and 229 versus `3 × 64 + 37`. Compare exact cost, winner, step-48 disposition, and evaluation count. Check guards, finite output, and reverse publication. |
| 3 | 96 generated instances spanning four families, four arms, and separate 10- and 30-second budgets. Interrupt and reconcile the 768-run ledger. Report Wilson intervals, verified score and AUC, TTFF, battery or EMI energy, clock stability, and energy per verified witness. |
| 4 | 27 matched systems across three weight ratios. Compare HTP Schur + NEON IR, Adreno Schur + NEON IR, and NEON Jacobi. Retain QNN profiles, independent residuals below `1e-12`, ill-conditioning fallback, and cold and amortized 20-step times. Report all Jacobi wins. |

The checked-in control graph is sequential. A signed passing predecessor enables its successor. The local JoVin adapter binds native source, AST, hardware, executable, and raw evidence identities with HMAC-SHA256. Mission Lab-style offline replay recomputes the gate predicates and checks the authenticated chain head. The Gate 0 software range and partition controls establish prerequisites for later hardware gates.
