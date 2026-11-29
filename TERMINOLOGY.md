# Terminology

Each name used in this project is tied below to the code that implements it. Each entry gives the claim it supports and the wording to avoid. Reviewers discount terms they cannot trace to the implementation, so every external description of the project should use this wording.

## Project name

### Holomorphic

**Supported claim:** the Adreno search uses a holomorphic polynomial relaxation of weighted MaxSAT and descends it with Wirtinger gradients.

[`kernels/hx1p_gate3_adreno.cl`](kernels/hx1p_gate3_adreno.cl) implements it as follows:

1. Each Boolean variable *x* becomes a complex variable *z* ∈ ℂ, where *z* = +1 means true and *z* = −1 means false (`literal_factor`).
2. A literal with sign *s* maps to the affine factor (1 − *s z*)/2. This factor is 0 exactly when the literal is satisfied.
3. A clause's violation is the product of its literal factors, *p_c(z)* = ∏ (1 − *s_i z_i*)/2. That product is a multilinear complex polynomial, so it is **holomorphic** in every *z_i*. The kernel evaluates it with prefix and suffix products (`prefix`, `suffix`).
4. The real objective is Σ *w_c |p_c(z)|²* + γ Σ |*z_i*² − 1|². The second term pins each *z* to the roots ±1. Hard clauses use an augmented Lagrangian with penalty ρ and complex multipliers λ (`lam_r`, `lam_i`).
5. Because |*p*|² is real-valued, it is *not* holomorphic itself. The kernel uses the conjugate (Wirtinger) derivative, `complex_mul(conj(derivative), effective)`, with a diagonal Gauss–Newton step size (`hii`).
6. Every 8 steps the kernel rounds sign(Re *z*) to a Boolean assignment and scores it with the exact 128-bit cost. Only exact, separately verified assignments count.

**Avoid:** "holomorphic computing", "holomorphic AI", and any suggestion of analytic continuation or contour integration. The holomorphy is in the clause polynomials only.

Short form: *"complex-valued (holomorphic-polynomial) continuous relaxation, solved by Wirtinger-gradient descent on the GPU, rounded and verified exactly."*

### Edge

**Supported claim:** runs completely on-device on a consumer fanless-class laptop SoC (Snapdragon X Plus X1P-42-100, about 12 W measured system power in the Gate 3 preflight). There are no cloud or network dependencies. Memory is held to one 64 MiB arena, enforced by the code ([`include/hx1p_types.h`](include/hx1p_types.h), `HX1P_ARENA_LIMIT`).

**Avoid:** "edge-scale", or edge claims for phones, microcontrollers or automotive parts. Only X1P-42-100 has been measured. See [QUALIFICATION.md](QUALIFICATION.md) for what other device classes would require.

### X1P

The Qualcomm part number prefix of the reference chip (X1P-42-100). It is a target designation, not a product version.

## Components

| Term | Meaning in the code | Do not say |
| --- | --- | --- |
| **HHX** | File-format prefix for the project's run schema and verifier (`hhx_wcnf_verify.exe`, `hhx-edge-x1p.gate3-run.v1`). Short for *Holomorphic Hybrid X1P*. | Use it in outward-facing text without expanding it |
| **Oryon CDCL** | Exact CPU solver: watched literals, first-UIP learning, VSIDS, phase saving, branch-and-bound on 128-bit costs ([`src/hx1p_oryon_cdcl_wmaxsat.c`](src/hx1p_oryon_cdcl_wmaxsat.c)). | "new SAT algorithm". CDCL is standard; the contribution is the integration and exact cost handling. |
| **Adreno swarm** | 192–512 independent relaxation chains, one OpenCL work-item per chain, structure-of-arrays layout, SplitMix64 seeding per chain and coordinate. | "swarm intelligence". There is no communication between chains. |
| **HTP Schur** | Hexagon NPU FP16 MatMul (`equilibrated_schur_matmul`) on diagonally equilibrated complex Schur-complement tiles. FP64 iterative refinement on the Oryon NEON units follows, with residual < 1e-12 and an explicit Jacobi fallback. | "NPU-accelerated solving". The NPU's effect on solve quality is not yet shown (Gate 4 pending). |
| **PI** (portfolio incumbent exchange) | CPU and GPU publish verified incumbents in both directions with release/acquire ordering ("reverse publication" = GPU → CPU). This is Arm C. | "hybrid AI" |
| **PG** (partial guidance) | Phase hints from the accelerator into CDCL, used only when confidence ≥ 0.80, they touch at most 10% of free variables, and a verified incumbent exists. Arm C + PG + HTP = Arm D. | |
| **Witness / credited witness** | A full assignment that the separate verifier process accepted (exit 0), with exact cost recomputed from the original WCNF. | "solution" for anything that was not verified |
| **TTFF** | Time to first feasible: the QPC timestamp of the first credited witness. Runs without one are right-censored. | |

## Evidence system

| Term | Meaning |
| --- | --- |
| **Gate** | A sequential acceptance test with predicates fixed in [SPEC_HHX_WOA_V1.md](SPEC_HHX_WOA_V1.md). A gate is unlocked only by a signed pass of its predecessor. |
| **JoVin** | The local receipt adapter ([`jovin/`](jovin/)). It is an append-only JSONL chain in which each receipt is HMAC-SHA256 authenticated and binds hashes of source, AST, hardware identity, executables and raw evidence. A trusted head is stored outside the tree. `verify`/`replay` recompute gate predicates offline. HMAC is symmetric, so this proves **integrity to the key holder**, not public non-repudiation. Public claims should use a published head hash or a future asymmetric signature (e.g. Ed25519 or Sigstore). |
| **Mission Lab** | The run and packaging layout (`mission_lab/runs/<run-id>/`, `MISSION_LAB.seal.json`). The seal binds the verdict and ZIP bytes to the chain head. |

## Instance families

The Gate 3 families come from [`fixtures/gate3/generator.py`](fixtures/gate3/generator.py). Each has a planted feasible solution.

| Family | Structure | Application analogue |
| --- | --- | --- |
| F1 SPECTRUM_KCOL | 3-coloring with exactly-one band per vertex; soft band preferences and adjacent-band interference | Radio frequency / channel assignment |
| F2 HAZARD_SENSOR | Covering clauses plus idle-pair exclusions; soft "do not install" costs | Sensor placement, set cover |
| F3 COALITION_HYPER | Not-all-equal hyperedges (hypergraph 2-coloring) with soft membership preferences | Set splitting, team / coalition formation |
| F4 COUPLED_SEPARATOR | 3-variable XOR (parity) constraints with fixed endpoints | Coding-theory and cryptanalysis-style parity systems |

**Avoid:** calling these "industrial benchmarks". They are synthetic analogues. Industrial claims require the MaxSAT Evaluation sets described in [QUALIFICATION.md](QUALIFICATION.md).
